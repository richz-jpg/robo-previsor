"""O caminho do Claude Code com um programa `claude` de mentira, e o da API com um cliente de mentira."""
import json
import os
import stat
from types import SimpleNamespace as N

import pytest

from robo import cerebro

SCRIPT = '''#!/usr/bin/env python3
import json, os, sys, time
modo = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "modo")).read()
pedido = sys.stdin.read()
json.dump({"args": sys.argv[1:], "env": dict(os.environ), "pedido": pedido, "cwd": os.listdir(".")},
          open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "visto.json"), "w"))
if modo == "demora": time.sleep(30)
if modo == "cota":
    print(json.dumps({"is_error": True, "result": "You've hit your limit \\u00b7 resets 3pm"})); sys.exit(1)
if modo == "sobrecarga":
    print(json.dumps({"is_error": True, "subtype": "success", "result": "API Error: 529 Overloaded",
                      "total_cost_usd": 0.2})); sys.exit(1)
if modo == "vaza":
    print(json.dumps({"is_error": True, "subtype": "error_during_execution",
                      "result": "Probability: 73%"})); sys.exit(1)
print(json.dumps({"is_error": False, "result": "ola", "total_cost_usd": 0.42,
  "usage": {"server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 2}},
  "modelUsage": {"claude-opus-5-6": {"webSearchRequests": 5}}}))
'''


@pytest.fixture
def claude(tmp_path, monkeypatch):
    prog = tmp_path / "claude"
    prog.write_text(SCRIPT)
    prog.chmod(prog.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("CLAUDE_BIN", str(prog))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "tok")
    monkeypatch.setenv("METACULUS_TOKEN", "segredo-metaculus")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    def modo(nome):
        (tmp_path / "modo").write_text(nome)
        return cerebro.ClaudeCode("medium", 5, 3), lambda: json.loads((tmp_path / "visto.json").read_text())

    return modo


async def test_claude_code_ambiente_limpo_e_so_busca(claude):
    c, visto = claude("normal")
    r = await c.pensar("sistema", "pedido")
    assert (r.texto, r.usd, r.buscas, r.paginas) == ("ola", 0.42, 5, 2)
    v = visto()
    assert v["pedido"] == "pedido" and v["cwd"] == []
    assert "segredo-metaculus" not in json.dumps(v)
    assert v["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == "tok"
    args = v["args"]
    assert args[args.index("--tools") + 1] == "WebSearch,WebFetch"
    assert args[args.index("--model") + 1] == "claude-opus-5-6"
    await c.pensar("sistema", "pedido", com_busca=False)
    args = visto()["args"]
    assert args[args.index("--tools") + 1] == "" and "--allowedTools" not in args


async def test_falha_diz_o_motivo_sem_mostrar_a_previsao(claude):
    c, _ = claude("sobrecarga")
    with pytest.raises(cerebro.FalhaDoClaude) as falha:
        await c.pensar("s", "p")
    assert "529" in falha.value.motivo and falha.value.usd == 0.2
    c, _ = claude("vaza")
    with pytest.raises(cerebro.FalhaDoClaude) as falha:
        await c.pensar("s", "p")
    assert falha.value.motivo == "saída 1, error_during_execution"
    gasto = cerebro.Gasto(teto_usd=1)
    gasto.soma("x", None, "erro", 0.2)
    assert (gasto.usd, gasto.falhas) == (0.2, 1)


async def test_claude_code_sem_cota_e_demora(claude):
    c, _ = claude("cota")
    with pytest.raises(cerebro.ErroDeCota):
        await c.pensar("s", "p")
    c, _ = claude("demora")
    with pytest.raises(TimeoutError):
        await c.pensar("s", "p", limite=0.5)


async def test_openrouter_usa_o_credito_do_torneio(claude, monkeypatch):
    c, visto = claude("normal")
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-123")
    await c.pensar("s", "p")
    env = visto()["env"]
    assert env["ANTHROPIC_BASE_URL"] == "https://openrouter.ai/api" and env["ANTHROPIC_AUTH_TOKEN"] == "or-123"


class ClienteFalso:
    def __init__(self, respostas):
        self.pedidos, self.respostas = [], list(respostas)
        self.beta = N(messages=N(stream=self._stream))

    def _stream(self, **pedido):
        self.pedidos.append({**pedido, "messages": list(pedido["messages"])})
        resposta = self.respostas.pop(0)

        class Fluxo:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get_final_message(self):
                return resposta

        return Fluxo()


def uso(**k):
    base = dict(input_tokens=1000, output_tokens=1000, cache_read_input_tokens=0, cache_creation_input_tokens=0,
                server_tool_use=N(web_search_requests=2, web_fetch_requests=1))
    return N(**{**base, **k})


async def test_api_continua_depois_da_pausa_e_soma_o_custo():
    pausa = N(stop_reason="pause_turn", usage=uso(), container=N(id="cont_1"),
              content=[N(type="text", text="searching"), N(type="web_search_tool_result")])
    fim = N(stop_reason="end_turn", usage=uso(), container=None,
            content=[N(type="text", text="let me check"), N(type="web_fetch_tool_result"),
                     N(type="text", text="final "), N(type="text", text="answer")])
    falso = ClienteFalso([pausa, fim])
    r = await cerebro.ApiAnthropic("medium", 60, 12, cliente=falso).pensar("s", "p")
    assert r.texto == "final answer"
    assert r.buscas == 4 and r.usd == pytest.approx(2 * (0.004 + 0.02 + 0.02))
    assert falso.pedidos[1]["container"] == "cont_1"
    assert falso.pedidos[1]["messages"][-1]["role"] == "assistant"
    p = falso.pedidos[0]
    assert p["model"] == "claude-opus-5-6" and p["thinking"] == {"type": "adaptive"}
    assert p["output_config"] == {"effort": "medium"} and "temperature" not in p


async def test_api_recusa_vira_erro():
    falso = ClienteFalso([N(stop_reason="refusal", usage=uso(), container=None, content=[])])
    with pytest.raises(RuntimeError, match="refusal"):
        await cerebro.ApiAnthropic("medium", 60, 12, cliente=falso).pensar("s", "p")


def test_escolha_do_cerebro(monkeypatch):
    for n in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "CEREBRO"):
        monkeypatch.delenv(n, raising=False)
    with pytest.raises(SystemExit, match="Falta a chave"):
        cerebro.escolhe("medium", 1, 1, 1)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert cerebro.escolhe("medium", 1, 1, 1).nome == "api"
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "x")
    assert cerebro.escolhe("medium", 1, 1, 1).nome == "claude-code"

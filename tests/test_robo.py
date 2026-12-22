"""O robô inteiro contra um Metaculus de mentira e um Claude de mentira: nenhum centavo gasto."""
from __future__ import annotations

import asyncio
import json
import logging
import re

import pytest
from forecasting_tools import MetaculusClient

import main
from robo import bot, cerebro, contexto
from robo.leitura import MARCA, PERCENTIS
from tests.falso_metaculus import SENHA, Metaculus, escala, pergunta


def responde(pedido: str, desvio: float = 0) -> str:
    """Responde no formato que o pedido pede, como um Claude obediente faria."""
    formato = pedido.rsplit("Then finish with exactly this:", 1)[1].split("# Your previous attempt")[0]
    if "Probability: ZZ%" in formato:
        fim = f"Probability: {30 + desvio}%"
    elif "P1: ZZ%" in formato:
        n = len(re.findall(r"^P\d+: ZZ%", formato, flags=re.M))
        fim = "\n".join(f"P{i}: {100 / n:.4f}%" for i in range(1, n + 1))
    elif "YYYY-MM-DD" in formato:
        fim = "\n".join(f"Percentile {p:g}: 2027-02-{i + 1:02d}" for i, p in enumerate(PERCENTIS))
    else:
        fim = "\n".join(f"Percentile {p:g}: {10 + i + desvio}" for i, p in enumerate(PERCENTIS))
    return f"# Research\nThe latest reading is 12 (https://example.com).\n{MARCA}\nTime left: 10 days.\n{fim}"


class CerebroFalso:
    nome, modelo, esforco, limite_segundos = "falso", "claude-opus-5-6", "medium", 900

    def __init__(self, faz=None):
        self.pedidos: list[tuple[str, bool]] = []
        self.faz = faz or (lambda pedido, n, busca: responde(pedido, desvio=n % 3))
        self.juntos = self.maximo_juntos = 0

    async def pensar(self, sistema, pedido, com_busca=True, limite=None):
        n = len(self.pedidos)
        self.pedidos.append((pedido, com_busca))
        self.juntos += 1
        self.maximo_juntos = max(self.maximo_juntos, self.juntos)
        await asyncio.sleep(0.002)
        self.juntos -= 1
        r = self.faz(pedido, n, com_busca)
        if isinstance(r, Exception):
            raise r
        return cerebro.Resposta(texto=r, usd=0.5, buscas=3)


@pytest.fixture(autouse=True)
def ambiente(monkeypatch):
    for nome in ("AGENTES", "TETO_USD_POR_RODADA", "MAX_PARALELO", "MAX_PERGUNTAS", "TORNEIOS", "CEREBRO"):
        monkeypatch.delenv(nome, raising=False)
    monkeypatch.setattr(contexto, "monta", lambda q: "")
    # As pausas da biblioteca (educação com o site e nova tentativa) não mudam o resultado do teste.
    monkeypatch.setattr("time.sleep", lambda s: None)


def cliente_de(m: Metaculus) -> MetaculusClient:
    return MetaculusClient(base_url=m.url, token=SENHA, sleep_seconds_between_requests=0, sleep_jitter_seconds=0)


def roda(m, monkeypatch, falso, agentes=3, torneios=("torneio",)):
    monkeypatch.setattr(main, "cria_cerebro", lambda: falso)
    cliente = cliente_de(m)
    perguntas, _ = main.perguntas_abertas(cliente, list(torneios))
    return main.rodada(cliente, perguntas, publica=True, agentes=agentes)


def todas():
    return [
        pergunta(1, "binary"),
        pergunta(2, "multiple_choice", options=["5", "15", "Over 50%: yes"], group_variable=""),
        pergunta(3, "numeric", scaling=escala(0, 40), open_lower_bound=False, open_upper_bound=True),
        pergunta(4, "numeric", scaling=escala(1, 1000, zero=0), open_lower_bound=True, open_upper_bound=True),
        pergunta(5, "discrete", scaling=escala(-0.5, 9.5, faixas=10), open_lower_bound=False, open_upper_bound=True),
        pergunta(6, "discrete", scaling=escala(-0.5, 99.5, faixas=100), open_lower_bound=False, open_upper_bound=False),
        pergunta(7, "date", scaling=escala(1798761600, 1806537600), open_lower_bound=False, open_upper_bound=True),
    ]


def test_todos_os_tipos_sao_aceitos_e_comentados(monkeypatch, capsys):
    monkeypatch.setenv("MAX_PARALELO", "4")
    m = Metaculus({"torneio": todas()})
    falso = CerebroFalso()
    assert roda(m, monkeypatch, falso) == 0
    assert m.recusas == []
    assert set(m.previsoes) == {1001, 1002, 1003, 1004, 1005, 1006, 1007}
    assert set(m.comentarios) == {1, 2, 3, 4, 5, 6, 7}
    assert len(falso.pedidos) == 21 and all(busca for _, busca in falso.pedidos)
    assert falso.maximo_juntos <= 4
    c = m.comentarios[1]
    assert c["is_private"] and c["included_forecast"]
    assert "The latest reading is 12" in c["text"] and "Time left: 10 days" in c["text"] and "claude-opus-5-6" in c["text"]
    assert m.previsoes[1001]["probability_yes"] == pytest.approx(0.31, abs=0.011)
    # O registro de um repositório público não pode entregar a previsão a outros competidores.
    saida = capsys.readouterr().out
    assert "31" not in saida and "Acme" not in saida


def test_previsao_numerica_cai_no_lugar_certo(monkeypatch):
    m = Metaculus({"torneio": [todas()[2], todas()[5]]})
    roda(m, monkeypatch, CerebroFalso(lambda p, n, b: responde(p)))
    # Mediana pedida: 16 numa faixa de 0 a 40, ou seja, ponto 80 de 200.
    assert m.previsoes[1003]["continuous_cdf"][80] == pytest.approx(0.5, abs=0.01)
    # Discreta de 0 a 99: P(até 16) fica na borda de cima da faixa do 16, o ponto 17.
    assert m.previsoes[1006]["continuous_cdf"][17] == pytest.approx(0.5, abs=0.01)


def test_nao_preve_duas_vezes_nem_o_que_ja_fechou(monkeypatch):
    feita = pergunta(1, "binary")
    feita["question"]["my_forecasts"] = {"history": [{"start_time": 1, "end_time": None, "forecast_values": [0.5, 0.5]}],
                                         "latest": None}
    m = Metaculus({"torneio": [feita, pergunta(2, "binary", fecha_em_min=2), pergunta(3, "binary")]})
    falso = CerebroFalso()
    roda(m, monkeypatch, falso)
    assert set(m.previsoes) == {1003}
    assert len(falso.pedidos) == 3


def test_resposta_torta_e_corrigida_sem_pesquisar_de_novo(monkeypatch):
    m = Metaculus({"torneio": [pergunta(1, "binary")]})
    falso = CerebroFalso(lambda p, n, b: responde(p) if "previous attempt" in p else "I think it is about 30%")
    assert roda(m, monkeypatch, falso, agentes=1) == 0
    assert [b for _, b in falso.pedidos] == [True, False]
    assert "I think it is about 30%" in falso.pedidos[1][0]
    assert m.previsoes[1001]["probability_yes"] == pytest.approx(0.30)


def test_um_agente_que_responde_basta(monkeypatch):
    m = Metaculus({"torneio": [pergunta(1, "binary")]})
    vistos = {"n": 0}

    def faz(p, n, b):
        vistos["n"] += 1
        return responde(p) if vistos["n"] == 9 else TimeoutError()

    assert roda(m, monkeypatch, CerebroFalso(faz)) == 0
    assert 1001 in m.previsoes


def test_perto_de_fechar_preve_sem_busca(monkeypatch):
    m = Metaculus({"torneio": [pergunta(1, "binary", fecha_em_min=40)]})
    falso = CerebroFalso(lambda p, n, busca: TimeoutError() if busca else responde(p))
    assert roda(m, monkeypatch, falso) == 0
    assert 1001 in m.previsoes


def test_longe_de_fechar_deixa_para_a_proxima_rodada(monkeypatch):
    m = Metaculus({"torneio": [pergunta(1, "binary", fecha_em_min=170)]})
    assert roda(m, monkeypatch, CerebroFalso(lambda p, n, busca: TimeoutError() if busca else responde(p))) == 1
    assert m.previsoes == {}


def test_sem_cota_para_a_rodada_e_avisa(monkeypatch, capsys):
    monkeypatch.setenv("MAX_PARALELO", "4")
    m = Metaculus({"torneio": [pergunta(i, "binary") for i in range(1, 9)]})
    falso = CerebroFalso(lambda p, n, b: cerebro.ErroDeCota("usage limit"))
    assert roda(m, monkeypatch, falso) == 1
    assert len(falso.pedidos) <= 4
    assert "PAREI ANTES DO FIM" in capsys.readouterr().out


def test_teto_de_gasto_segura(monkeypatch):
    monkeypatch.setenv("TETO_USD_POR_RODADA", "2")
    monkeypatch.setenv("MAX_PARALELO", "1")
    m = Metaculus({"torneio": [pergunta(i, "binary") for i in range(1, 9)]})
    falso = CerebroFalso()
    assert roda(m, monkeypatch, falso) == 1
    assert len(falso.pedidos) == 4  # 4 chamadas de US$ 0,50


def test_comentario_que_falha_e_tentado_de_novo(monkeypatch):
    m = Metaculus({"torneio": [pergunta(1, "binary")]})
    m.falhas_no_comentario = 2
    assert roda(m, monkeypatch, CerebroFalso()) == 0
    assert 1 in m.comentarios


def test_torneio_que_nao_existe_e_pulado(monkeypatch, capsys):
    m = Metaculus({"torneio": [pergunta(1, "binary")]})
    assert roda(m, monkeypatch, CerebroFalso(), torneios=("ainda-nao-abriu", "torneio")) == 0
    assert 1001 in m.previsoes and "ainda-nao-abriu: não abriu (400)" in capsys.readouterr().out


def test_unidade_errada_e_devolvida_ao_agente(monkeypatch):
    m = Metaculus({"torneio": [pergunta(1, "numeric", scaling=escala(1_000_000, 5_000_000),
                                        open_lower_bound=True, open_upper_bound=True)]})

    def faz(p, n, b):
        if "previous attempt" not in p:
            return responde(p)
        fim = "\n".join(f"Percentile {x:g}: {2_000_000 + 50_000 * i}" for i, x in enumerate(PERCENTIS))
        return f"note\n{MARCA}\n{fim}"

    assert roda(m, monkeypatch, CerebroFalso(faz), agentes=1) == 0
    assert 1001 in m.previsoes


def test_placar(monkeypatch, capsys):
    ps = [pergunta(i, "binary", status="resolved") for i in range(1, 131)]
    for p in ps[:120]:
        p["question"]["my_forecasts"] = {"history": [{"start_time": 1, "end_time": None, "forecast_values": [0.5, 0.5]}],
                                         "latest": None, "score_data": {"spot_peer_score": 10}}
    m = Metaculus({"torneio": ps})
    main.placar(cliente_de(m), ["torneio"])
    saida = capsys.readouterr().out
    assert "130 encerradas, 120 previstas, 10 sem previsão" in saida and "+1200 no total" in saida


def test_senha_errada(monkeypatch, capsys):
    m = Metaculus({"torneio": []})
    monkeypatch.setattr(main, "cria_cerebro", lambda: CerebroFalso())
    ruim = MetaculusClient(base_url=m.url, token="errada", sleep_seconds_between_requests=0, sleep_jitter_seconds=0)
    assert main.verificar(ruim) == 1
    assert "recusou a senha" in capsys.readouterr().out


def test_nao_deixa_espiar_pergunta_de_torneio(monkeypatch):
    monkeypatch.setenv("METACULUS_TOKEN", "x")
    monkeypatch.setattr("sys.argv", ["main.py", "--modo", "torneio", "--sem-enviar"])
    with pytest.raises(SystemExit, match="só existe no modo teste"):
        main.main()


def test_mais_de_cem_perguntas_abertas(monkeypatch):
    m = Metaculus({"torneio": [pergunta(i, "binary") for i in range(1, 106)]})
    perguntas, _ = main.perguntas_abertas(cliente_de(m), ["torneio"])
    assert len(perguntas) == 105

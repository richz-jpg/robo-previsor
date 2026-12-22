"""
Quem pensa: o Claude Opus 5.6 pesquisando na internet e prevendo na mesma conversa.

Dois caminhos, escolhidos pelo segredo que existir (ou por CEREBRO):
- claude-code: `claude -p`, pago pela assinatura do Claude (CLAUDE_CODE_OAUTH_TOKEN, criado com
  `claude setup-token`) ou pelo crédito do OpenRouter que o Metaculus dá (OPENROUTER_API_KEY);
- api: API da Anthropic (ANTHROPIC_API_KEY), paga por uso.

O agente lê páginas de estranhos, então ele só tem busca e leitura de páginas: sem terminal, sem
arquivos e sem ver a senha do Metaculus.

O modo de chamar o Claude Code em ambiente limpo vem de GeiserX/metaculus-forecasting-bot (MIT).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

MODELO = "claude-opus-5-6"
# US$ por milhão de tokens do Opus 5.6 e US$ por busca (tabela de dezembro de 2026).
PRECO = {"entrada": 4.0, "saida": 20.0, "cache_lido": 0.20, "cache_gravado": 5.0}
PRECO_BUSCA = 0.01


class ErroDeCota(RuntimeError):
    """Acabou o limite da assinatura ou o crédito: não adianta tentar de novo nesta rodada."""


class TetoDeGasto(RuntimeError):
    """A rodada chegou no limite de gasto escolhido."""


class FalhaDoClaude(RuntimeError):
    """Uma chamada que não deu certo. `motivo` pode ir para o registro público: nunca traz a previsão."""

    def __init__(self, detalhe: str, motivo: str, usd: float = 0.0):
        super().__init__(detalhe)
        self.motivo = motivo
        self.usd = usd


@dataclass
class Resposta:
    texto: str
    usd: float = 0.0
    buscas: int = 0
    paginas: int = 0
    segundos: float = 0.0


@dataclass
class Gasto:
    """Soma da rodada. O teto é conferido antes de cada chamada nova."""

    teto_usd: float
    usd: float = 0.0
    chamadas: int = 0
    falhas: int = 0
    buscas: int = 0
    linhas: list[dict] = field(default_factory=list)

    def confere(self) -> None:
        if self.usd >= self.teto_usd:
            raise TetoDeGasto(f"gasto da rodada chegou em US$ {self.usd:.2f} (teto US$ {self.teto_usd:.2f})")

    def soma(self, etiqueta: str, r: Resposta | None, erro: str = "", usd_da_falha: float = 0.0) -> None:
        self.chamadas += 1
        if r is None:
            self.falhas += 1
            self.usd += usd_da_falha
            self.linhas.append({"pergunta": etiqueta, "erro": erro[:200]})
            return
        self.usd += r.usd
        self.buscas += r.buscas
        self.linhas.append(
            {"pergunta": etiqueta, "usd": round(r.usd, 4), "buscas": r.buscas, "paginas": r.paginas,
             "segundos": round(r.segundos)}
        )


def _sem_cota(texto: str) -> bool:
    baixo = texto.lower()
    return any(
        s in baixo
        for s in ("usage limit", "hit your limit", "limit reached", "credit balance", "insufficient credits",
                  "insufficient_quota", "billing", "oauth token has expired", "invalid api key",
                  "authentication_error", "please run /login")
    )


class ClaudeCode:
    nome = "claude-code"

    def __init__(self, esforco: str, limite_segundos: int, teto_por_chamada_usd: float, modelo: str = MODELO):
        self.esforco = esforco
        self.limite_segundos = limite_segundos
        self.teto_por_chamada_usd = teto_por_chamada_usd
        self.modelo = modelo

    def _comando(self, sistema: str, com_busca: bool) -> list[str]:
        ferramentas = "WebSearch,WebFetch" if com_busca else ""
        comando = [
            os.getenv("CLAUDE_BIN", "claude"), "-p",
            "--output-format", "json",
            "--model", self.modelo,
            "--effort", self.esforco,
            "--no-session-persistence",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--setting-sources", "",
            "--max-budget-usd", f"{self.teto_por_chamada_usd:g}",
            "--system-prompt", sistema,
            "--tools", ferramentas,
        ]
        if com_busca:
            comando += ["--allowedTools", ferramentas]
        return comando

    @staticmethod
    def _ambiente(pasta: str) -> dict[str, str]:
        """Só o que o Claude precisa. A senha do Metaculus nunca entra aqui."""
        env = {
            "HOME": pasta,
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LANG": "en_US.UTF-8",
            "CLAUDE_CONFIG_DIR": os.path.join(pasta, "config"),
            "DISABLE_AUTOUPDATER": "1",
            "DISABLE_TELEMETRY": "1",
        }
        for nome in ("HTTPS_PROXY", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "SYSTEMROOT", "APPDATA", "USERPROFILE"):
            if os.environ.get(nome):
                env[nome] = os.environ[nome]
        if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            env["CLAUDE_CODE_OAUTH_TOKEN"] = os.environ["CLAUDE_CODE_OAUTH_TOKEN"]
        elif os.environ.get("OPENROUTER_API_KEY"):
            env.update(
                ANTHROPIC_BASE_URL="https://openrouter.ai/api",
                ANTHROPIC_AUTH_TOKEN=os.environ["OPENROUTER_API_KEY"],
                ANTHROPIC_API_KEY="",
            )
        return env

    async def pensar(
        self, sistema: str, pergunta: str, com_busca: bool = True, limite: float | None = None
    ) -> Resposta:
        inicio = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="robo-") as pasta:
            os.makedirs(os.path.join(pasta, "config"))
            trabalho = os.path.join(pasta, "vazia")
            os.makedirs(trabalho)
            processo = await asyncio.create_subprocess_exec(
                *self._comando(sistema, com_busca), cwd=trabalho, env=self._ambiente(pasta),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            try:
                saida, erro = await asyncio.wait_for(
                    processo.communicate(pergunta.encode()), limite or self.limite_segundos
                )
            except (asyncio.TimeoutError, asyncio.CancelledError):
                processo.kill()
                await processo.wait()
                raise
        try:
            dados = json.loads(saida.decode() or "{}")
        except json.JSONDecodeError:
            dados = {}
        texto = dados.get("result") or ""
        if processo.returncode != 0 or dados.get("is_error") or not texto:
            detalhe = f"{texto} {dados.get('subtype', '')} {erro.decode(errors='replace')[-400:]}".strip()
            mensagem = f"claude -p falhou (saída {processo.returncode}): {detalhe}"
            if _sem_cota(detalhe):
                raise ErroDeCota(mensagem)
            motivo = f"saída {processo.returncode}, {dados.get('subtype') or 'sem relatório'}"
            if texto.startswith("API Error"):
                motivo += f", {texto[:160]}"
            elif not texto:
                motivo += ", resposta vazia"
            raise FalhaDoClaude(mensagem, motivo, float(dados.get("total_cost_usd") or 0))
        uso = (dados.get("usage") or {}).get("server_tool_use") or {}
        por_modelo = (dados.get("modelUsage") or {}).values()
        buscas = max(uso.get("web_search_requests") or 0, sum(m.get("webSearchRequests") or 0 for m in por_modelo))
        return Resposta(
            texto=texto,
            usd=float(dados.get("total_cost_usd") or 0),
            buscas=buscas,
            paginas=uso.get("web_fetch_requests") or 0,
            segundos=time.monotonic() - inicio,
        )


class ApiAnthropic:
    nome = "api"

    def __init__(self, esforco: str, limite_segundos: int, max_buscas: int, cliente=None, modelo: str = MODELO):
        import anthropic

        self._anthropic = anthropic
        self.cliente = cliente or anthropic.AsyncAnthropic(max_retries=4)
        self.esforco = esforco
        self.limite_segundos = limite_segundos
        self.max_buscas = max_buscas
        self.modelo = modelo

    def _ferramentas(self) -> list[dict]:
        return [
            {"type": "web_search_20260318", "name": "web_search", "max_uses": self.max_buscas},
            {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": self.max_buscas,
             "max_content_tokens": 25_000},
        ]

    async def pensar(
        self, sistema: str, pergunta: str, com_busca: bool = True, limite: float | None = None
    ) -> Resposta:
        return await asyncio.wait_for(self._conversa(sistema, pergunta, com_busca), limite or self.limite_segundos)

    async def _conversa(self, sistema: str, pergunta: str, com_busca: bool) -> Resposta:
        inicio = time.monotonic()
        mensagens: list[dict] = [{"role": "user", "content": pergunta}]
        total = Resposta(texto="")
        container: str | None = None
        for _ in range(8):
            pedido = dict(
                model=self.modelo,
                max_tokens=32_000,
                system=sistema,
                messages=mensagens,
                thinking={"type": "adaptive"},
                output_config={"effort": self.esforco},
                cache_control={"type": "ephemeral"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            if com_busca:
                pedido["tools"] = self._ferramentas()
            if container:
                pedido["container"] = container
            try:
                async with self.cliente.beta.messages.stream(**pedido) as fluxo:
                    resposta = await fluxo.get_final_message()
            except (self._anthropic.AuthenticationError, self._anthropic.PermissionDeniedError) as e:
                raise ErroDeCota(str(e)) from e
            except self._anthropic.BadRequestError as e:
                raise (ErroDeCota if _sem_cota(str(e)) else RuntimeError)(str(e)) from e
            self._soma_uso(total, resposta.usage)
            if getattr(resposta, "container", None):
                container = resposta.container.id
            if resposta.stop_reason == "pause_turn":
                mensagens.append({"role": "assistant", "content": resposta.content})
                continue
            if resposta.stop_reason != "end_turn":
                raise RuntimeError(f"a API parou com {resposta.stop_reason}")
            total.texto = self._texto_final(resposta.content)
            total.segundos = time.monotonic() - inicio
            if not total.texto:
                raise RuntimeError("a API respondeu sem texto")
            return total
        raise RuntimeError("a pesquisa passou de 8 pausas sem terminar")

    @staticmethod
    def _texto_final(conteudo) -> str:
        """O texto depois da última ferramenta: antes dela só há avisos do tipo 'vou buscar'."""
        partes: list[str] = []
        for bloco in conteudo:
            if bloco.type == "text":
                partes.append(bloco.text)
            elif bloco.type.endswith("tool_result"):
                partes.clear()
        return "".join(partes).strip()

    @staticmethod
    def _soma_uso(total: Resposta, uso) -> None:
        total.usd += (
            (uso.input_tokens or 0) * PRECO["entrada"]
            + (uso.output_tokens or 0) * PRECO["saida"]
            + (uso.cache_read_input_tokens or 0) * PRECO["cache_lido"]
            + (uso.cache_creation_input_tokens or 0) * PRECO["cache_gravado"]
        ) / 1e6
        servidor = getattr(uso, "server_tool_use", None)
        if servidor:
            buscas = getattr(servidor, "web_search_requests", 0) or 0
            total.buscas += buscas
            total.paginas += getattr(servidor, "web_fetch_requests", 0) or 0
            total.usd += buscas * PRECO_BUSCA


def escolhe(esforco: str, limite_segundos: int, teto_por_chamada_usd: float, max_buscas: int):
    pedido = os.getenv("CEREBRO", "auto").strip() or "auto"
    tem_assinatura = bool(os.getenv("CLAUDE_CODE_OAUTH_TOKEN"))
    tem_api = bool(os.getenv("ANTHROPIC_API_KEY"))
    tem_openrouter = bool(os.getenv("OPENROUTER_API_KEY"))
    if pedido == "auto":
        pedido = "claude-code" if tem_assinatura else "api" if tem_api else "claude-code" if tem_openrouter else ""
    if pedido == "claude-code":
        if not (tem_assinatura or tem_openrouter):
            raise SystemExit("Falta CLAUDE_CODE_OAUTH_TOKEN (criado com `claude setup-token`) ou OPENROUTER_API_KEY.")
        return ClaudeCode(esforco, limite_segundos, teto_por_chamada_usd)
    if pedido == "api":
        if not tem_api:
            raise SystemExit("Falta ANTHROPIC_API_KEY.")
        return ApiAnthropic(esforco, limite_segundos, max_buscas)
    raise SystemExit(
        "Falta a chave do Claude: crie o segredo CLAUDE_CODE_OAUTH_TOKEN (assinatura) ou ANTHROPIC_API_KEY (API)."
    )

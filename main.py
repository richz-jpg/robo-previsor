"""
Robô previsor para os torneios de bots do Metaculus.

  python main.py --modo verificar   confere as senhas e a busca, sem prever nada
  python main.py --modo teste       prevê na área de testes do Metaculus (não vale ponto)
  python main.py --modo torneio     prevê nas perguntas abertas dos torneios (é o que roda sozinho)
  python main.py --modo placar      mostra quantas perguntas foram previstas, perdidas e os pontos
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

import dotenv

dotenv.load_dotenv()
os.environ.setdefault("LITELLM_LOG", "ERROR")

from forecasting_tools import (  # noqa: E402
    ApiFilter,
    BinaryQuestion,
    DateQuestion,
    MetaculusClient,
    MultipleChoiceQuestion,
    NumericQuestion,
)

from robo import cerebro as cerebros  # noqa: E402
from robo.bot import RoboPrevisor, _nome  # noqa: E402

logger = logging.getLogger("robo")

AREA_DE_TESTES = "bot-testing-area"
# O nome da temporada muda três vezes por ano. Um torneio que ainda não existe é só pulado, então o
# próximo já fica na lista (nome previsto pelo padrão das temporadas passadas; confira em janeiro).
TORNEIOS_PADRAO = "minibench,fall-futureeval-2026,spring-futureeval-2027"
SUPORTADAS = (BinaryQuestion, MultipleChoiceQuestion, NumericQuestion, DateQuestion)


def numero(nome: str, padrao: float) -> float:
    bruto = (os.getenv(nome) or "").strip().replace(",", ".")
    try:
        return float(bruto) if bruto else padrao
    except ValueError:
        raise SystemExit(f"{nome} precisa ser um número, e veio {bruto!r}.")


def cria_cerebro():
    return cerebros.escolhe(
        esforco=(os.getenv("ESFORCO") or "medium").strip(),
        limite_segundos=int(numero("LIMITE_SEGUNDOS", 900)),
        teto_por_chamada_usd=numero("TETO_USD_POR_AGENTE", 3),
        max_buscas=int(numero("MAX_BUSCAS", 12)),
    )


def cria_robo(cerebro, gasto, publica: bool, agentes: int, cliente) -> RoboPrevisor:
    return RoboPrevisor(
        cerebro=cerebro,
        gasto=gasto,
        max_paralelo=int(numero("MAX_PARALELO", 6)),
        research_reports_per_question=agentes,
        predictions_per_research_report=1,
        publish_reports_to_metaculus=publica,
        enable_summarize_research=False,
        extra_metadata_in_explanation=True,
        required_successful_predictions=0,  # um agente que responde já basta: pergunta perdida custa mais
        parameters_to_exclude_from_config_dict=["cerebro", "gasto"],
        llms={"default": f"{cerebro.modelo} ({cerebro.nome}, effort {cerebro.esforco}), {agentes} independent agents"},
        metaculus_client=cliente,
    )


def busca_perguntas(cliente, torneio: str, situacoes: list[str]) -> list:
    """Todas as páginas. Sem dizer um número, a biblioteca devolve só as 100 primeiras perguntas."""
    filtro = ApiFilter(allowed_tournaments=[torneio], allowed_statuses=situacoes)
    return asyncio.run(
        cliente.get_questions_matching_filter(filtro, num_questions=2000, error_if_question_target_missed=False)
    )


def perguntas_abertas(cliente, torneios: list[str]) -> tuple[list, list[str]]:
    perguntas, falhas, vistos = [], [], set()
    for torneio in torneios:
        try:
            achadas = busca_perguntas(cliente, torneio, ["open"])
        except Exception as e:  # noqa: BLE001 - um torneio fora do ar não pode parar os outros
            codigo = getattr(getattr(e, "response", None), "status_code", None)
            print(f"{torneio}: não abriu ({codigo or type(e).__name__})")
            if codigo not in (400, 404):
                falhas.append(torneio)
            continue
        novas = [q for q in achadas if not q.already_forecasted and q.id_of_question not in vistos]
        vistos.update(q.id_of_question for q in novas)
        fora = [q for q in novas if not isinstance(q, SUPORTADAS)]
        perguntas += [q for q in novas if isinstance(q, SUPORTADAS)]
        print(f"{torneio}: {len(achadas)} abertas, {len(novas)} sem previsão minha" +
              (f", {len(fora)} de tipo sem suporte" if fora else ""))
    longe = datetime.max.replace(tzinfo=timezone.utc)
    perguntas.sort(key=lambda q: _com_fuso(q.close_time) or longe)  # quem fecha antes vai primeiro
    return perguntas, falhas


def _com_fuso(quando):
    return quando.replace(tzinfo=timezone.utc) if quando and quando.tzinfo is None else quando


def rodada(cliente, perguntas: list, publica: bool, agentes: int) -> int:
    if not perguntas:
        print("Nenhuma pergunta nova. Nada foi gasto.")
        return 0
    cerebro = cria_cerebro()
    gasto = cerebros.Gasto(teto_usd=numero("TETO_USD_POR_RODADA", 25))
    robo = cria_robo(cerebro, gasto, publica, agentes, cliente)
    print(f"{len(perguntas)} pergunta(s), {agentes} agente(s) cada, {cerebro.modelo} por {cerebro.nome}")
    relatorios = asyncio.run(robo.forecast_questions(perguntas, return_exceptions=True))
    feitas = 0
    for pergunta, r in zip(perguntas, relatorios):
        if isinstance(r, BaseException):
            print(f"  ✗ {_nome(pergunta)}: {type(r).__name__}")
            logger.error("%s: %s", _nome(pergunta), str(r)[:600])
        else:
            feitas += 1
            print(f"  ✓ {_nome(pergunta)}: {'enviada' if publica else 'feita, sem enviar'}")
    print(
        f"Feitas {feitas} de {len(perguntas)}. Chamadas: {gasto.chamadas} ({gasto.falhas} falharam), "
        f"{gasto.buscas} buscas, custo de tabela US$ {gasto.usd:.2f}."
    )
    if gasto.chamadas > gasto.falhas and gasto.buscas == 0:
        print("ATENÇÃO: nenhum agente fez busca. Rode --modo verificar.")
    if robo.parou:
        print(f"PAREI ANTES DO FIM: {robo.parou[:300]}")
    return 1 if robo.parou or feitas == 0 else 0


def uma_de_cada_tipo(perguntas: list) -> list:
    escolhidas = {}
    for q in perguntas:
        escolhidas.setdefault(type(q).__name__, q)
    return list(escolhidas.values())


def verificar(cliente) -> int:
    ok = True
    try:
        cliente.get_current_user_id()
        print("✓ Senha do Metaculus aceita")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"✗ Metaculus recusou a senha: {str(e)[:300]}")
    cerebro = cria_cerebro()
    try:
        r = asyncio.run(
            cerebro.pensar(
                "Answer in one short sentence.",
                "Search the web for today's date and the top world news headline, and tell me both with the source.",
            )
        )
        print(f"✓ {cerebro.modelo} respondeu por {cerebro.nome} em {r.segundos:.0f} s (US$ {r.usd:.3f} de tabela)")
        if r.buscas or r.paginas:
            print(f"✓ Busca na internet funcionando ({r.buscas} busca(s))")
        else:
            ok = False
            print("✗ O Claude respondeu sem usar a busca. O robô perderia para os outros assim.")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"✗ O Claude não respondeu: {str(e)[:400]}")
    return 0 if ok else 1


def placar(cliente, torneios: list[str]) -> int:
    for torneio in torneios:
        try:
            perguntas = busca_perguntas(cliente, torneio, ["closed", "resolved"])
        except Exception as e:  # noqa: BLE001
            print(f"{torneio}: não abriu ({type(e).__name__})")
            continue
        minhas, pontos = 0, []
        for q in perguntas:
            meu = (q.api_json.get("question") or {}).get("my_forecasts") or {}
            if not (meu.get("latest") or meu.get("history")):
                continue
            minhas += 1
            valor = (meu.get("score_data") or {}).get("spot_peer_score")
            if valor is not None:
                pontos.append(valor * (q.question_weight if q.question_weight is not None else 1))
        print(f"{torneio}: {len(perguntas)} encerradas, {minhas} previstas, {len(perguntas) - minhas} sem previsão minha")
        if pontos:
            print(f"  pontos: {sum(pontos):+.0f} no total, {sum(pontos) / len(pontos):+.1f} por pergunta em {len(pontos)} resolvidas")
    return 0


def main() -> int:
    argumentos = argparse.ArgumentParser(description="Robô previsor do Metaculus")
    argumentos.add_argument("--modo", choices=["verificar", "teste", "torneio", "placar"], default="torneio")
    argumentos.add_argument("--sem-enviar", action="store_true", help="só no modo teste: prevê e não envia")
    opcoes = argumentos.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    if not os.getenv("METACULUS_TOKEN"):
        raise SystemExit("Falta METACULUS_TOKEN (Metaculus > Settings > My Forecasting Bots).")
    if opcoes.sem_enviar and opcoes.modo != "teste":
        # Ver a previsão de uma pergunta aberta antes de enviar é proibido pela regra do torneio.
        raise SystemExit("--sem-enviar só existe no modo teste.")

    cliente = MetaculusClient()
    torneios = [t.strip() for t in (os.getenv("TORNEIOS") or TORNEIOS_PADRAO).split(",") if t.strip()]
    agentes = max(1, int(numero("AGENTES", 3)))

    if opcoes.modo == "verificar":
        return verificar(cliente)
    if opcoes.modo == "placar":
        return placar(cliente, torneios)
    if opcoes.modo == "teste":
        abertas = busca_perguntas(cliente, AREA_DE_TESTES, ["open"])
        return rodada(cliente, uma_de_cada_tipo([q for q in abertas if isinstance(q, SUPORTADAS)]),
                      publica=not opcoes.sem_enviar, agentes=agentes)
    perguntas, falhas = perguntas_abertas(cliente, torneios)
    saida = rodada(cliente, perguntas[: int(numero("MAX_PERGUNTAS", 10))], publica=True, agentes=agentes)
    return saida or (1 if falhas else 0)


if __name__ == "__main__":
    sys.exit(main())

"""
O que o robô entrega pronto ao Opus antes da pesquisa: preços de mercados de previsão e, quando a
pergunta aponta para uma série do FRED, quanto a série costuma andar no mesmo prazo.

Tudo aqui é ajuda, nunca condição: se um site falhar, a pergunta segue sem aquele pedaço.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
from datetime import datetime, timezone

import numpy as np
import requests

logger = logging.getLogger(__name__)

ESPERA = 15
CABECALHO = {"User-Agent": "forecasting-bot/0.1", "Accept": "application/json, text/csv;q=0.9, */*;q=0.5"}

COMUNS = set(
    """a an and any are as at be been before after between by do does for from has have how if in into is it its
    many more most much no not of on or over than that the their there these this to under until up what when
    which who will with within would by end year month day week question following least least value close
    exceed above below higher lower greater less january february march april may june july august september
    october november december new first last next per percent according reported report""".split()
)


def palavras_chave(titulo: str, maximo: int = 6) -> list[str]:
    """Nomes próprios primeiro, depois as outras palavras cheias, na ordem em que aparecem."""
    palavras = re.findall(r"[A-Za-zÀ-ÿ][\w'’&.-]*[\w]|[A-Z]{2,}", titulo)
    cheias = [p for p in palavras if p.lower() not in COMUNS and len(p) > 1]
    proprias = [p for i, p in enumerate(cheias) if p[0].isupper() and not (i == 0 and p.lower() in COMUNS)]
    ordem: list[str] = []
    for p in proprias + cheias:
        if p.lower() not in {o.lower() for o in ordem}:
            ordem.append(p)
    return ordem[:maximo]


def _parecidos(titulo: str, chaves: list[str]) -> int:
    baixo = titulo.lower()
    return sum(1 for c in chaves if c.lower() in baixo)


def _busca_json(url: str, parametros: dict):
    r = requests.get(url, params=parametros, headers=CABECALHO, timeout=ESPERA)
    r.raise_for_status()
    return r.json()


def _manifold(termo: str, chaves: list[str]) -> list[dict]:
    dados = _busca_json(
        "https://api.manifold.markets/v0/search-markets",
        {"term": termo, "filter": "open", "contractType": "BINARY", "sort": "score", "limit": 10},
    )
    return [
        {
            "onde": "Manifold (play money)",
            "pergunta": m["question"],
            "preco": f"YES {m['probability']:.0%}",
            "peso": f"{m.get('uniqueBettorCount', 0)} traders",
            "fecha": _dia(m.get("closeTime")),
            "nota": _parecidos(m["question"], chaves),
        }
        for m in dados
        if m.get("probability") is not None and not m.get("isResolved")
    ]


def _polymarket(termo: str, chaves: list[str]) -> list[dict]:
    dados = _busca_json(
        "https://gamma-api.polymarket.com/public-search",
        {"q": termo, "limit_per_type": 5, "events_status": "active"},
    )
    linhas = []
    for evento in dados.get("events") or []:
        for m in evento.get("markets") or []:
            if m.get("closed") or not m.get("active", True):
                continue
            nomes, precos = _lista(m.get("outcomes")), _lista(m.get("outcomePrices"))
            if not nomes or len(nomes) != len(precos):
                continue
            linhas.append(
                {
                    "onde": "Polymarket",
                    "pergunta": m.get("question") or evento.get("title", ""),
                    "preco": f"{nomes[0]} {float(precos[0]):.1%}",
                    "peso": f"US$ {float(m.get('volume') or 0):,.0f} traded",
                    "fecha": (m.get("endDate") or "")[:10],
                    "nota": _parecidos(f"{evento.get('title', '')} {m.get('question', '')}", chaves),
                }
            )
    return linhas


def _lista(valor) -> list:
    if isinstance(valor, str):
        try:
            valor = json.loads(valor)
        except json.JSONDecodeError:
            return []
    return valor if isinstance(valor, list) else []


def _dia(milissegundos) -> str:
    try:
        return datetime.fromtimestamp(milissegundos / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OverflowError, OSError):
        return "?"


def mercados(titulo: str, maximo: int = 10) -> str:
    chaves = palavras_chave(titulo)
    if not chaves:
        return ""
    linhas: list[dict] = []
    for fonte in (_polymarket, _manifold):
        for termo in (" ".join(chaves[:4]), " ".join(chaves[:2])):
            try:
                achados = [x for x in fonte(termo, chaves) if x["nota"] >= min(2, len(chaves))]
            except Exception as e:  # noqa: BLE001 - site fora do ar não pode parar a previsão
                logger.warning("mercado indisponível (%s): %s", fonte.__name__, type(e).__name__)
                break
            if achados:
                linhas += achados
                break
    if not linhas:
        return ""
    linhas.sort(key=lambda x: -x["nota"])
    corpo = "\n".join(
        f"- {x['onde']}: \"{_limpa(x['pergunta'])}\": {x['preco']}, {x['peso']}, closes {x['fecha']}"
        for x in linhas[:maximo]
    )
    return (
        "# Prediction markets found by keyword (prices as of now)\n"
        "They may be about something else, or have other rules or dates. Check before you use one.\n" + corpo + "\n"
    )


def _limpa(texto: str) -> str:
    return re.sub(r"\s+", " ", texto).replace('"', "'")[:220]


def series_do_fred(texto: str) -> list[str]:
    achados = re.findall(r"fred\.stlouisfed\.org/(?:series|graph/\?(?:[^\s)\]]*&)?id=)/?([A-Za-z0-9_]+)", texto)
    return list(dict.fromkeys(a.upper() for a in achados))[:2]


def _le_fred(serie: str) -> tuple[list[str], np.ndarray]:
    r = requests.get(
        "https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": serie}, headers=CABECALHO, timeout=ESPERA
    )
    r.raise_for_status()
    dias, valores = [], []
    for linha in list(csv.reader(io.StringIO(r.text)))[1:]:
        if len(linha) >= 2 and re.match(r"\d{4}-\d{2}-\d{2}$", linha[0]):
            try:
                valores.append(float(linha[1]))
                dias.append(linha[0])
            except ValueError:
                continue
    return dias, np.array(valores)


def resumo_da_serie(serie: str, dias: list[str], valores: np.ndarray, ate: datetime | None) -> str:
    """Quanto a série andou, no passado, no mesmo número de leituras que falta até a resolução."""
    if len(valores) < 60:
        return ""
    datas = np.array(dias, dtype="datetime64[D]").astype(int)
    passo = float(np.median(np.diff(datas[-60:])))
    ultimo = datetime.strptime(dias[-1], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    falta = (ate - ultimo).days if ate else 0
    dias_por_leitura = 7 / 5 if passo <= 1 else passo
    leituras = int(max(1, round(falta / dias_por_leitura)))
    if leituras > len(valores) // 4:
        return ""
    recentes = valores[-(750 if passo <= 1 else 240):]
    mudancas = recentes[leituras:] - recentes[:-leituras]
    if len(mudancas) < 30:
        return ""
    cortes = (5, 10, 25, 50, 75, 90, 95)
    q = np.percentile(mudancas, cortes)
    ultimas = ", ".join(f"{d}: {v:g}" for d, v in zip(dias[-6:], valores[-6:]))
    tabela = ", ".join(f"{c}%: {valores[-1] + x:.6g}" for c, x in zip(cortes, q))
    return (
        f"# History of the FRED series {serie}\n"
        f"Latest readings: {ultimas}\n"
        f"About {leituras} new reading(s) are due before the expected resolution. Adding past changes over "
        f"{leituras} reading(s) ({len(mudancas)} windows, since {dias[-len(recentes)]}) to the latest value gives these "
        f"percentiles: {tabela}. Past changes do not know today's news. Check that this is the series and the date "
        f"that the question uses.\n"
    )


def monta(questao) -> str:
    texto = "\n".join(
        str(x or "") for x in (questao.question_text, questao.background_info, questao.resolution_criteria,
                               questao.fine_print)
    )
    partes = []
    try:
        partes.append(mercados(questao.question_text))
    except Exception as e:  # noqa: BLE001
        logger.warning("mercados falharam: %s", type(e).__name__)
    for serie in series_do_fred(texto):
        try:
            partes.append(resumo_da_serie(serie, *_le_fred(serie), questao.scheduled_resolution_time))
        except Exception as e:  # noqa: BLE001
            logger.warning("FRED %s falhou: %s", serie, type(e).__name__)
    return "\n".join(p for p in partes if p) + ("\n" if any(partes) else "")

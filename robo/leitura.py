"""
Lê a resposta final do Opus sem usar outro modelo.

Uma resposta fora do formato levanta ValueError: o agente é avisado do erro e tenta de novo
(ver bot.py), e uma opinião que continuar ilegível é descartada em vez de virar um palpite torto.

A ideia de ler linhas fixas com regex vem de GeiserX/metaculus-forecasting-bot (MIT).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

PERCENTIS = (2.5, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 97.5)
MARCA = "=== FORECAST ==="

_NUMERO = r"[-+−]?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?|[-+−]?\.\d+"


def bloco_final(texto: str) -> str:
    """O trecho depois da última marca de previsão. Sem a marca, não há resposta."""
    if MARCA not in texto:
        raise ValueError(f"the line '{MARCA}' is missing")
    return texto.rsplit(MARCA, 1)[1]


def _numero(bruto: str) -> float:
    limpo = bruto.replace("*", "").replace("`", "").replace("$", "").replace("€", "").strip()
    achado = re.match(rf"({_NUMERO})\s*%?\s*(?:\(.*\))?\s*$", limpo)
    if not achado:
        raise ValueError(f"cannot read a plain number in {bruto!r}")
    return float(achado.group(1).replace(",", "").replace("−", "-"))


def ler_probabilidade(texto: str) -> float:
    achados = re.findall(
        r"^[\s*>-]*Probability\**\s*:\s*\**\s*(\d+(?:\.\d+)?)\s*%", bloco_final(texto), flags=re.I | re.M
    )
    if not achados:
        raise ValueError("no line 'Probability: ZZ%'")
    valor = float(achados[-1]) / 100
    if not 0 <= valor <= 1:
        raise ValueError(f"probability out of range: {achados[-1]}%")
    return valor


def _normaliza(rotulo: str) -> str:
    return re.sub(r"\s+", " ", rotulo.replace("*", "").replace("`", "").strip().strip("\"'").strip()).casefold()


def ler_tabela(texto: str, rotulos: list[str]) -> dict[str, float]:
    """
    Linhas 'P1: 12%' ... 'Pn: 3%', uma por opção, na ordem dada.

    As opções são numeradas porque nomes de opção podem conter dois-pontos, porcentagens ou
    ser pedaço uns dos outros ('5' e '15'), o que quebra a leitura pelo nome.
    """
    bloco = bloco_final(texto)
    valores: dict[int, float] = {}
    for indice, valor in re.findall(
        r"^[\s*>-]*P(\d+)\**\s*(?:\([^\n]*?\)\s*)?:\s*\**\s*(\d+(?:\.\d+)?)\s*%", bloco, flags=re.M
    ):
        valores[int(indice)] = float(valor)
    faltam = [i for i in range(1, len(rotulos) + 1) if i not in valores]
    if faltam:
        raise ValueError(f"missing probability lines for: {', '.join(f'P{i}' for i in faltam)}")
    sobram = [i for i in valores if i > len(rotulos) or i < 1]
    if sobram:
        raise ValueError(f"lines that match no option: {', '.join(f'P{i}' for i in sobram)}")
    total = sum(valores.values())
    if not 95 <= total <= 105:
        raise ValueError(f"the probabilities add up to {total:g}%, they must add up to 100%")
    return {rotulo: valores[i] / total for i, rotulo in enumerate(rotulos, start=1)}


def _linhas_percentis(texto: str) -> dict[float, str]:
    bloco = bloco_final(texto)
    linhas: dict[float, str] = {}
    for p, valor in re.findall(
        r"^[\s*>-]*Percentile\s*(\d+(?:\.\d+)?)\**\s*:\s*([^\n]+)$", bloco, flags=re.I | re.M
    ):
        linhas[float(p)] = valor
    faltam = [p for p in PERCENTIS if p not in linhas]
    if faltam:
        raise ValueError(f"missing lines for percentiles: {', '.join(f'{p:g}' for p in faltam)}")
    return {p: linhas[p] for p in PERCENTIS}


def _confere_ordem(pares: list[tuple[float, float]]) -> list[tuple[float, float]]:
    for (p1, v1), (p2, v2) in zip(pares, pares[1:]):
        if v2 < v1:
            raise ValueError(f"percentile {p2 * 100:g} is lower than percentile {p1 * 100:g}")
    if pares[0][1] == pares[-1][1]:
        raise ValueError("all percentiles are equal")
    return pares


def ler_percentis(texto: str) -> list[tuple[float, float]]:
    return _confere_ordem([(p / 100, _numero(v)) for p, v in _linhas_percentis(texto).items()])


def ler_datas(texto: str) -> list[tuple[float, float]]:
    pares = []
    for p, bruto in _linhas_percentis(texto).items():
        achado = re.search(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?", bruto)
        if not achado:
            raise ValueError(f"no date YYYY-MM-DD in {bruto!r}")
        ano, mes, dia, hora, minuto = (int(x) if x else 0 for x in achado.groups())
        pares.append((p / 100, datetime(ano, mes, dia, hora, minuto, tzinfo=timezone.utc).timestamp()))
    return _confere_ordem(pares)

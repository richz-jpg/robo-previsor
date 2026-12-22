"""
Transforma os percentis do Opus na curva acumulada que o Metaculus aceita, e junta várias curvas.

Regras do Metaculus (https://www.metaculus.com/api/, "CDF generation details"), para N faixas:
- a curva tem N+1 pontos; o primeiro é P(resultado < limite de baixo) e o último P(<= limite de cima);
- limite fechado: a curva começa em 0 (ou termina em 1); aberto: sobra ao menos 0,1% do lado de fora;
- cada faixa tem ao menos 0,01/N e no máximo 0,2 * 200/N.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.interpolate import PchipInterpolator
from scipy.stats import norm

FAIXAS_PADRAO = 200


def posicao(valor: float, baixo: float, alto: float, zero: float | None) -> float:
    """Lugar do valor no eixo da pergunta: 0 no limite de baixo, 1 no de cima. Aceita fora disso."""
    if zero is None:
        return (valor - baixo) / (alto - baixo)
    # Escala logarítmica: abaixo do ponto zero o log não existe, então o valor vai para bem perto dele.
    piso = zero + (baixo - zero) * 1e-6
    valor = max(valor, piso)
    return math.log((valor - zero) / (baixo - zero)) / math.log((alto - zero) / (baixo - zero))


def nominal(local: float, baixo: float, alto: float, zero: float | None) -> float:
    if zero is None:
        return baixo + (alto - baixo) * local
    return zero + (baixo - zero) * ((alto - zero) / (baixo - zero)) ** local


def padroniza(curva: np.ndarray, aberto_baixo: bool, aberto_alto: bool) -> np.ndarray:
    """Aplica as regras do Metaculus sem mudar o formato da previsão além do necessário."""
    curva = np.maximum.accumulate(np.clip(np.asarray(curva, dtype=float), 0.0, 1.0))
    n = len(curva) - 1
    base = 0.0 if aberto_baixo else curva[0]
    topo = 1.0 if aberto_alto else curva[-1]
    if topo - base <= 0:
        raise ValueError("a previsão ficou toda fora dos limites da pergunta")
    curva = (curva - base) / (topo - base)
    folga = 0.001 * (int(aberto_baixo) + int(aberto_alto))
    local = np.linspace(0, 1, n + 1)
    curva = (0.99 - folga) * curva + 0.01 * local + (0.001 if aberto_baixo else 0.0)

    teto = 0.2 * FAIXAS_PADRAO / n * 0.95
    passos = np.diff(curva)
    if teto < 1 and passos.max() > teto:
        # O que passa do teto é dividido entre as faixas que ainda têm espaço, as vizinhas primeiro.
        passos = _espalha(passos, teto)
        curva = np.concatenate([[curva[0]], curva[0] + np.cumsum(passos)])
    if not aberto_baixo:
        curva[0] = 0.0
    if not aberto_alto:
        curva[-1] = 1.0
    return np.round(np.clip(curva, 0.0, 1.0), 10)


def _espalha(passos: np.ndarray, teto: float) -> np.ndarray:
    passos = passos.copy()
    for i in np.argsort(-passos):
        excesso = passos[i] - teto
        if excesso <= 0:
            break
        passos[i] = teto
        distancia = 1
        while excesso > 1e-15 and distancia < len(passos):
            vizinhos = [j for j in (i - distancia, i + distancia) if 0 <= j < len(passos)]
            espaco = np.array([max(0.0, teto - passos[j]) for j in vizinhos])
            if espaco.sum() > 0:
                dado = np.minimum(espaco, excesso * espaco / espaco.sum())
                for j, d in zip(vizinhos, dado):
                    passos[j] += d
                excesso -= dado.sum()
            distancia += 1
    return passos


def curva_de_percentis(
    pares: list[tuple[float, float]],
    baixo: float,
    alto: float,
    zero: float | None,
    aberto_baixo: bool,
    aberto_alto: bool,
    pontos: int = FAIXAS_PADRAO + 1,
) -> np.ndarray:
    """
    pares: [(0.025, valor), ..., (0.975, valor)], valores em ordem.

    Interpola no espaço normal (probit), o que dá caudas que caem aos poucos depois do último
    percentil em vez de parar de repente.
    """
    xs = np.array([posicao(v, baixo, alto, zero) for _, v in pares])
    zs = norm.ppf([p for p, _ in pares])
    # Percentis com o mesmo valor marcam um degrau: a curva sobe numa largura mínima antes dele.
    largura = 1e-6
    for i in range(1, len(xs)):
        if xs[i] <= xs[i - 1]:
            xs[i] = xs[i - 1] + largura
    interpola = PchipInterpolator(xs, zs)
    locais = np.linspace(0, 1, pontos)
    saida = np.empty(pontos)
    # Inclinação das pontas medida em alguns percentis, para um par quase igual não virar parede.
    incl_baixo = max((zs[2] - zs[0]) / (xs[2] - xs[0]), 1e-9)
    incl_alto = max((zs[-1] - zs[-3]) / (xs[-1] - xs[-3]), 1e-9)
    for k, x in enumerate(locais):
        if x < xs[0]:
            z = zs[0] + (x - xs[0]) * incl_baixo
        elif x > xs[-1]:
            z = zs[-1] + (x - xs[-1]) * incl_alto
        else:
            z = float(interpola(x))
        saida[k] = norm.cdf(z)
    if not aberto_baixo and saida[0] >= 1 - 1e-9 or not aberto_alto and saida[-1] <= 1e-9:
        raise ValueError("the forecast lies outside the closed bounds of the question")
    return padroniza(saida, aberto_baixo, aberto_alto)


def curva_de_faixas(
    dentro: list[float], abaixo: float, acima: float, aberto_baixo: bool, aberto_alto: bool
) -> np.ndarray:
    """Curva de uma pergunta discreta a partir da chance de cada valor possível."""
    total = sum(dentro) + (abaixo if aberto_baixo else 0) + (acima if aberto_alto else 0)
    if total <= 0:
        raise ValueError("the probabilities add up to zero")
    inicio = abaixo / total if aberto_baixo else 0.0
    curva = np.concatenate([[inicio], inicio + np.cumsum(np.array(dentro) / total)])
    if not aberto_alto:
        curva[-1] = 1.0
    return padroniza(curva, aberto_baixo, aberto_alto)


def media(curvas: list[np.ndarray]) -> np.ndarray:
    """
    Média ponto a ponto. Cada curva já respeita as regras e as regras são lineares, então a média
    também respeita. A média guarda uma parte da aposta de cada agente: errar feio custa menos.
    """
    if not curvas:
        raise ValueError("nenhuma curva para juntar")
    if len({len(c) for c in curvas}) != 1:
        raise ValueError("curvas de tamanhos diferentes")
    return np.round(np.mean(np.stack(curvas), axis=0), 10)


def confere(curva: np.ndarray, aberto_baixo: bool, aberto_alto: bool) -> None:
    """Última trava antes de enviar: melhor falhar aqui do que o Metaculus recusar."""
    n = len(curva) - 1
    passos = np.diff(curva)
    if not np.all(np.isfinite(curva)):
        raise ValueError("curva com valor inválido")
    if passos.min() < 0.01 / n * 0.99:
        raise ValueError(f"faixa pequena demais: {passos.min():.2e}")
    if passos.max() > 0.2 * FAIXAS_PADRAO / n + 1e-9:
        raise ValueError(f"faixa concentrada demais: {passos.max():.3f}")
    if aberto_baixo and curva[0] < 0.001 - 1e-9 or not aberto_baixo and curva[0] != 0:
        raise ValueError(f"começo da curva errado: {curva[0]}")
    if aberto_alto and curva[-1] > 0.999 + 1e-9 or not aberto_alto and curva[-1] != 1:
        raise ValueError(f"fim da curva errado: {curva[-1]}")

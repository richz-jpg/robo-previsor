import numpy as np
import pytest
from scipy.stats import norm

from robo import curva
from robo.leitura import PERCENTIS


def pares_normais(media, desvio):
    return [(p / 100, float(norm.ppf(p / 100, media, desvio))) for p in PERCENTIS]


@pytest.mark.parametrize("aberto_baixo", [True, False])
@pytest.mark.parametrize("aberto_alto", [True, False])
def test_curva_normal_respeita_regras_e_acerta_percentis(aberto_baixo, aberto_alto):
    c = curva.curva_de_percentis(pares_normais(50, 10), 0, 100, None, aberto_baixo, aberto_alto)
    curva.confere(c, aberto_baixo, aberto_alto)
    assert len(c) == 201
    assert c[100] == pytest.approx(0.5, abs=0.01)
    assert c[120] == pytest.approx(norm.cdf(1), abs=0.01)
    assert c[80] == pytest.approx(norm.cdf(-1), abs=0.01)


def test_mil_curvas_sorteadas_sempre_passam_na_conferencia():
    rng = np.random.default_rng(7)
    for _ in range(1000):
        baixo = rng.normal(0, 100)
        alto = baixo + 10 ** rng.uniform(-2, 6)
        zero = baixo - 10 ** rng.uniform(-3, 3) if rng.random() < 0.3 else None
        ab, aa = rng.random() < 0.5, rng.random() < 0.5
        pontos = int(rng.choice([201, 201, 201, 11, 41, 101]))
        centro = baixo + (alto - baixo) * rng.uniform(0.02, 0.98)
        larg = (alto - baixo) * 10 ** rng.uniform(-5, 0)
        valores = np.sort(centro + larg * rng.standard_t(3, len(PERCENTIS)))
        if rng.random() < 0.2:
            valores[2:6] = valores[2]
        pares = [(p / 100, float(v)) for p, v in zip(PERCENTIS, valores)]
        c = curva.curva_de_percentis(pares, baixo, alto, zero, ab, aa, pontos)
        curva.confere(c, ab, aa)


def test_previsao_muito_concentrada_fica_no_teto_sem_sair_do_lugar():
    c = curva.curva_de_percentis(pares_normais(50, 0.001), 0, 100, None, True, True)
    curva.confere(c, True, True)
    assert c[95] < 0.03 and c[105] > 0.97


def test_cauda_fora_do_limite_aberto_vira_chance_fora():
    c = curva.curva_de_percentis(pares_normais(100, 10), 0, 100, None, True, True)
    assert c[-1] == pytest.approx(0.5, abs=0.02)


def test_escala_logaritmica_ida_e_volta():
    for x in (0, 0.2, 0.7, 1):
        v = curva.nominal(x, 10, 10000, 5)
        assert curva.posicao(v, 10, 10000, 5) == pytest.approx(x)


def test_escala_logaritmica_igual_a_da_biblioteca():
    from forecasting_tools import NumericDistribution, Percentile

    d = NumericDistribution(
        declared_percentiles=[Percentile(percentile=0.1, value=20), Percentile(percentile=0.9, value=900)],
        open_upper_bound=True, open_lower_bound=True, upper_bound=10000, lower_bound=10, zero_point=5, cdf_size=201,
    )
    for x in (0.1, 0.5, 0.9):
        assert curva.nominal(x, 10, 10000, 5) == pytest.approx(d._cdf_location_to_nominal_location(x))
        assert curva.posicao(300, 10, 10000, 5) == pytest.approx(d._nominal_location_to_cdf_location(300))


def test_discreta_exata():
    c = curva.curva_de_faixas([0.1, 0.6, 0.2, 0.1], 0, 0, False, False)
    curva.confere(c, False, False)
    assert np.diff(c) == pytest.approx([0.1, 0.6, 0.2, 0.1], abs=0.01)


def test_media_respeita_regras_e_guarda_a_minoria():
    a = curva.curva_de_percentis(pares_normais(30, 2), 0, 100, None, True, False)
    b = curva.curva_de_percentis(pares_normais(70, 2), 0, 100, None, True, False)
    m = curva.media([a, a, b])
    curva.confere(m, True, False)
    assert m[100] == pytest.approx(2 / 3, abs=0.01)


def test_toda_fora_de_limite_fechado_falha():
    with pytest.raises(ValueError):
        curva.curva_de_percentis(pares_normais(1000, 1), 0, 100, None, False, False)

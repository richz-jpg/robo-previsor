from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from robo import contexto


def test_palavras_chave():
    assert contexto.palavras_chave("Will the Fed cut rates at the January 2027 FOMC meeting?")[:2] == ["Fed", "FOMC"]


def test_mercados_filtra_o_que_nao_tem_a_ver(monkeypatch):
    def falso(url, parametros):
        if "manifold" in url:
            return [
                {"question": "Will the Fed cut rates at FOMC in Jan?", "probability": 0.2, "uniqueBettorCount": 40,
                 "closeTime": 1800000000000},
                {"question": "Will it rain?", "probability": 0.5},
            ]
        return {"events": [{"title": "Fed FOMC January", "markets": [
            {"question": "Fed cut rates?", "outcomes": '["Yes", "No"]', "outcomePrices": '["0.17", "0.83"]',
             "closed": False, "active": True, "endDate": "2027-01-28T00:00:00Z", "volume": "1234567.8"},
            {"question": "old Fed cut", "outcomes": '["Yes"]', "outcomePrices": '["1"]', "closed": True}]}]}

    monkeypatch.setattr(contexto, "_busca_json", falso)
    t = contexto.mercados("Will the Fed cut rates at the January 2027 FOMC meeting?")
    assert "Yes 17.0%" in t and "US$ 1,234,568" in t and "YES 20%" in t
    assert "rain" not in t and "old Fed" not in t


def test_site_fora_do_ar_nao_para(monkeypatch):
    def quebra(*a, **k):
        raise ConnectionError()

    monkeypatch.setattr(contexto, "_busca_json", quebra)
    assert contexto.mercados("Will the Fed cut rates?") == ""


def test_fred_acha_a_serie_e_resume():
    assert contexto.series_do_fred("see https://fred.stlouisfed.org/series/DGS10.") == ["DGS10"]
    assert contexto.series_do_fred("https://fred.stlouisfed.org/graph/?g=x&id=UNRATE") == ["UNRATE"]
    rng = np.random.default_rng(1)
    dias, d = [], datetime(2024, 1, 1, tzinfo=timezone.utc)
    while len(dias) < 700:
        if d.weekday() < 5:
            dias.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=1)
    valores = 4 + np.cumsum(rng.normal(0, 0.05, 700))
    fim = datetime.strptime(dias[-1], "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=14)
    t = contexto.resumo_da_serie("DGS10", dias, valores, fim)
    assert "About 10 new reading(s)" in t
    q5 = float(t.split("5%: ")[1].split(",")[0])
    q95 = float(t.split("95%: ")[1].split(".  Past")[0].split(". Past")[0])
    assert q95 - q5 == pytest.approx(2 * 1.645 * 0.05 * 10**0.5, rel=0.35)

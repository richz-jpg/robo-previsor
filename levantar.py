"""Só leitura: que torneios do Metaculus estão abertos para este robô, e quantas perguntas têm."""
import json, os, time, urllib.error, urllib.parse, urllib.request
from collections import Counter

API = "https://www.metaculus.com/api"
CAB = {"Authorization": f"Token {os.environ['METACULUS_TOKEN']}", "Accept": "application/json"}


def le(caminho, **q):
    url = f"{API}{caminho}" + ("?" + urllib.parse.urlencode(q, doseq=True) if q else "")
    for t in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=CAB), timeout=40) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(8 * (t + 1)); continue
            return {"erro": e.code}
        finally:
            time.sleep(1.2)
    return {"erro": 429}


def conta(slug, **q):
    r = le("/posts/", tournaments=slug, limit=1, with_cp="false", **q)
    return r.get("count", r.get("erro", "?"))


lista = le("/projects/tournaments/")
lista = lista if isinstance(lista, list) else lista.get("results", [])
print("total na lista:", len(lista))
linhas = {}
for p in lista:
    if p.get("is_ongoing") or (p.get("forecasting_end_date") or p.get("close_date") or "9") > "2026-12-22":
        linhas[p.get("slug") or str(p["id"])] = p
for extra in ("minibench", "fall-futureeval-2026", "spring-futureeval-2027", "metaculus-cup-fall-2026",
              "metaculus-cup-spring-2027", "market-pulse-26q4", "market-pulse-27q1"):
    if extra not in linhas:
        linhas[extra] = le(f"/projects/tournaments/{extra}/")
for slug, p in linhas.items():
    if "erro" in p:
        print(f"T|{slug}|erro {p['erro']}"); continue
    print("T|" + "|".join(str(x) for x in (
        slug, p.get("name"), "premio", p.get("prize_pool"), "inicio", (p.get("start_date") or "")[:10],
        "prev_ate", (p.get("forecasting_end_date") or "")[:10], "fecha", (p.get("close_date") or "")[:10],
        "robos", p.get("bot_leaderboard_status"), "permissao", p.get("user_permission"),
        "total", p.get("questions_count"), "abertas", conta(slug, statuses="open"),
        "abertas_robo", conta(slug, statuses="open", forecast_type=["binary", "multiple_choice", "numeric", "discrete", "date"]))))

for slug in ("minibench", "fall-futureeval-2026", "metaculus-cup-fall-2026", "market-pulse-26q4"):
    dias, pos = Counter(), 0
    while pos < 600:
        r = le("/posts/", tournaments=slug, limit=100, offset=pos, order_by="-published_at", with_cp="false")
        itens = r.get("results") or []
        for i in itens:
            dias[(i.get("open_time") or i.get("published_at") or "?")[:10]] += 1
        pos += 100
        if len(itens) < 100:
            break
    print(f"D|{slug}|" + " ".join(f"{d}:{n}" for d, n in sorted(dias.items())[-60:]))

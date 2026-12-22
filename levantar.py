"""Só leitura: janelas das perguntas, quantas abriram por dia e o que as páginas dizem sobre robôs."""
import json, os, re, time, urllib.error, urllib.parse, urllib.request

API = "https://www.metaculus.com/api"
CAB = {"Authorization": f"Token {os.environ['METACULUS_TOKEN']}", "Accept": "application/json"}


def le(caminho, **q):
    url = f"{API}{caminho}" + ("?" + urllib.parse.urlencode(q, doseq=True) if q else "")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=CAB), timeout=40) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"erro": e.code}
    finally:
        time.sleep(1)


for slug in ("33016", "market-pulse-26q4", "fall-futureeval-2026", "minibench"):
    p = le(f"/projects/tournaments/{slug}/")
    txt = re.sub(r"<[^>]+>|\s+", " ", " ".join(str(p.get(k) or "") for k in ("description", "subtitle")))
    print(f"P|{slug}|", {k: p.get(k) for k in ("prize_pool", "bot_leaderboard_status", "forecasting_end_date", "score_type")})
    for f in re.split(r"(?<=[.!?])\s+", txt):
        if re.search(r"\bbots?\b|\bprizes?\b|eligib|paid|payout|\bAI\b", f, re.I):
            print(f"F|{slug}|{f[:400]}")

for slug, n in (("fall-futureeval-2026", 60), ("minibench", 60), ("33016", 30), ("metaculus-cup-fall-2026", 60)):
    r = le("/posts/", tournaments=slug, limit=n, order_by="-published_at", with_cp="false")
    for i in r.get("results") or []:
        q = i.get("question") or {}
        ini, fim = q.get("open_time") or i.get("open_time") or "", q.get("scheduled_close_time") or i.get("scheduled_close_time") or ""
        meu = bool(((q.get("my_forecasts") or {}).get("latest")))
        print(f"Q|{slug}|{ini[:16]}|{fim[:16]}|{i.get('status')}|{q.get('type') or 'grupo'}|{'minha' if meu else '-'}")

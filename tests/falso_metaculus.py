"""Um Metaculus de mentira: mesma forma de resposta da API, e as mesmas recusas para previsão inválida."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

SENHA = "senha-de-teste"


def pergunta(id_: int, tipo: str, fecha_em_min: float = 180, status: str = "open", **extra) -> dict:
    agora = datetime.now(timezone.utc)
    base = {
        "id": id_ + 1000,
        "title": f"Question {id_} about Acme Rocket launches?",
        "status": status,
        "type": tipo,
        "description": "Background text.",
        "resolution_criteria": "Resolves per https://example.com/data.",
        "fine_print": "",
        "unit": "",
        "open_time": (agora - timedelta(hours=1)).isoformat(),
        "scheduled_close_time": (agora + timedelta(minutes=fecha_em_min)).isoformat(),
        "scheduled_resolve_time": (agora + timedelta(days=10)).isoformat(),
        "question_weight": 1.0,
        "resolution": None,
        "my_forecasts": {"history": [], "latest": None, "score_data": {}},
        "aggregations": {"recency_weighted": {"history": [], "latest": None}},
    }
    base.update(extra)
    return {
        "id": id_,
        "title": base["title"],
        "published_at": agora.isoformat(),
        "nr_forecasters": 3,
        "forecasts_count": 3,
        "status": status,
        "projects": {"default_project": {"id": 1, "visibility": "unlisted"}, "tournament": [{"slug": "torneio"}]},
        "question": base,
    }


def escala(minimo, maximo, zero=None, faixas=200):
    return {
        "range_min": minimo, "range_max": maximo, "zero_point": zero, "inbound_outcome_count": faixas,
        "nominal_min": None, "nominal_max": None, "continuous_range": None,
    }


class Metaculus:
    def __init__(self, torneios: dict[str, list[dict]]):
        self.torneios = torneios
        self.previsoes: dict[int, dict] = {}
        self.comentarios: dict[int, dict] = {}
        self.recusas: list[str] = []
        self.falhas_no_comentario = 0
        dono = self

        class Atende(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _responde(self, codigo, corpo):
                dados = json.dumps(corpo).encode()
                self.send_response(codigo)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            def _entra(self):
                if self.headers.get("Authorization") != f"Token {SENHA}":
                    self._responde(401, {"detail": "Invalid token."})
                    return False
                return True

            def do_GET(self):
                if not self._entra():
                    return
                url = urlparse(self.path)
                q = parse_qs(url.query)
                if url.path.endswith("/users/me/"):
                    return self._responde(200, {"id": 42, "username": "robo"})
                nome = q["tournaments"][0]
                if nome not in dono.torneios:
                    return self._responde(400, {"tournaments": ["does not exist"]})
                achadas = [p for p in dono.torneios[nome] if p["status"] in q["statuses"]]
                inicio = int(q["offset"][0])
                self._responde(200, {"results": achadas[inicio: inicio + 100]})

            def do_POST(self):
                corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not self._entra():
                    return
                if self.path.endswith("/questions/forecast/"):
                    for item in corpo:
                        problema = dono.confere(item)
                        if problema:
                            dono.recusas.append(problema)
                            return self._responde(400, {"detail": problema})
                        dono.previsoes[item["question"]] = item
                    return self._responde(201, {})
                if self.path.endswith("/comments/create/"):
                    if dono.falhas_no_comentario > 0:
                        dono.falhas_no_comentario -= 1
                        return self._responde(503, {"detail": "try later"})
                    dono.comentarios[corpo["on_post"]] = corpo
                    return self._responde(201, {})
                self._responde(404, {})

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), Atende)
        self.url = f"http://127.0.0.1:{self.servidor.server_port}/api"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    def confere(self, item: dict) -> str:
        """As regras publicadas em https://www.metaculus.com/api/ para cada tipo de pergunta."""
        q = next(p["question"] for ps in self.torneios.values() for p in ps if p["question"]["id"] == item["question"])
        if q["type"] == "binary":
            return "" if 0.001 <= item["probability_yes"] <= 0.999 else "binary out of range"
        if q["type"] == "multiple_choice":
            p = item["probability_yes_per_category"]
            if set(p) != set(q["options"]):
                return "wrong options"
            if any(not 0.001 <= x <= 0.999 for x in p.values()):
                return "option out of range"
            return "" if abs(sum(p.values()) - 1) < 1e-6 else "options do not add up to 1"
        c = item["continuous_cdf"]
        n = q["scaling"]["inbound_outcome_count"]
        passos = [b - a for a, b in zip(c, c[1:])]
        if len(c) != n + 1:
            return f"cdf must have {n + 1} points, has {len(c)}"
        if min(passos) < 0.01 / n - 1e-9:
            return "cdf step too small"
        if max(passos) > 0.2 * 200 / n + 1e-9:
            return "cdf step too large"
        if (c[0] < 0.001 - 1e-9) if q["open_lower_bound"] else c[0] != 0:
            return "bad lower end"
        if (c[-1] > 0.999 + 1e-9) if q["open_upper_bound"] else c[-1] != 1:
            return "bad upper end"
        return ""

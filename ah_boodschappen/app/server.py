"""Kleine webserver. Start: python -m app.server  (open daarna http://localhost:8765)

Luistert op het hele netwerk, zodat je hem ook op je iPad of telefoon opent
via http://<ip-van-je-laptop>:8765 (zelfde wifi).
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import planner
from .ah_client import LOGIN_URL, make_client

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
CONFIG_FILE = Path(os.environ.get("AH_CONFIG_FILE") or ROOT / "config.json")


_job = {"running": False, "result": None, "error": None, "started": 0.0}
_job_lock = threading.Lock()


def _build(client) -> None:
    try:
        _job["result"] = planner.build_proposal(client, load_config())
        _job["error"] = None
    except Exception as e:  # noqa: BLE001
        _job["error"] = str(e)
    finally:
        _job["running"] = False


def proposal_status(client, fresh: bool) -> dict:
    """Voorstel maken duurt even (veel AH-calls). Doe het op de achtergrond en laat de pagina pollen."""
    with _job_lock:
        if fresh and not _job["running"]:
            _job["result"] = None
        if _job["result"] is not None and not _job["running"]:
            return _job["result"]
        if not _job["running"]:
            _job.update(running=True, error=None, started=time.time())
            threading.Thread(target=_build, args=(client,), daemon=True).start()
        return {"pending": True, "seconds": int(time.time() - _job["started"]), "error": _job["error"]}


def load_config() -> dict:
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


class Handler(BaseHTTPRequestHandler):
    client = None

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def log_message(self, *args):  # stil
        pass

    def do_GET(self):
        if self.path.split("?")[0] in ("/", "/index.html"):
            body = (STATIC / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/status":
            cfg = load_config()
            logged = cfg["mode"] != "ah" or self.client.logged_in()
            self._json({"mode": cfg["mode"], "logged_in": logged, "login_url": LOGIN_URL})
        elif self.path.split("?")[0] == "/api/proposal":
            self._json(proposal_status(self.client, "fresh=1" in self.path))
        else:
            self._json({"error": "niet gevonden"}, 404)

    def do_POST(self):
        data = self._body()
        if self.path == "/api/submit":
            items = planner.merge_items(data.get("items", []))
            self._json(planner.submit(self.client, items, data.get("slot_id"),
                                      data.get("recipe_ids", []), data.get("slot_label")))
        elif self.path == "/api/reserve":
            try:
                self._json(self.client.reserve_slot(data.get("slot_id", "")))
            except Exception as e:  # noqa: BLE001
                self._json({"ok": False, "log": [str(e)]})
        elif self.path == "/api/login":
            raw = (data.get("code") or "").strip()
            code = raw.split("code=", 1)[1].split("&", 1)[0] if "code=" in raw else raw
            if not code:
                self._json({"ok": False, "error": "geen code ingevuld"})
                return
            try:
                self.client.login_with_code(code)
                self._json({"ok": True})
                return
            except Exception as e:  # noqa: BLE001
                first = str(e)
            # Code en refresh token zien er hetzelfde uit: probeer het ook als refresh token.
            old = dict(self.client.tokens)
            try:
                self.client.tokens = {"refresh_token": code}
                self.client._refresh()
                self._json({"ok": True})
            except Exception as e:  # noqa: BLE001
                self.client.tokens = old
                self._json({"ok": False, "error": f"{first} | als refresh token: {e}"})
        elif self.path == "/api/login_refresh":
            rt = (data.get("refresh_token") or "").strip().strip('"')
            if not rt:
                self._json({"ok": False, "error": "geen refresh token ingevuld"})
                return
            old = dict(self.client.tokens)
            try:
                self.client.tokens = {"refresh_token": rt}
                self.client._refresh()
                self._json({"ok": True})
            except Exception as e:  # noqa: BLE001
                self.client.tokens = old
                self._json({"ok": False, "error": str(e)})
        elif self.path == "/api/pantry":
            cfg = load_config()
            cfg["pantry"] = sorted({p.strip().lower() for p in data.get("pantry", []) if p.strip()})
            CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
            _job["result"] = None
            self._json({"pantry": cfg["pantry"]})
        else:
            self._json({"error": "niet gevonden"}, 404)


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "localhost"


def _keep_alive(client, every_hours: float = 12) -> None:
    """Ververs de AH-login regelmatig, zodat hij niet verloopt als de app een tijd niet gebruikt wordt."""
    while True:
        time.sleep(every_hours * 3600)
        try:
            if client.logged_in():
                client._refresh()
                print("AH-login ververst")
        except Exception as e:  # noqa: BLE001
            print(f"AH-login verversen mislukt: {e}")


def _prewarm(client, every_hours: float = 6) -> None:
    """Maak het voorstel alvast klaar (bij opstarten en elke paar uur), zodat de pagina direct opent."""
    while True:
        if client.logged_in() and not _job["running"]:
            proposal_status(client, fresh=True)
        time.sleep(every_hours * 3600)


def main():
    cfg = load_config()
    Handler.client = make_client(cfg["mode"])
    if cfg["mode"] == "ah":
        threading.Thread(target=_keep_alive, args=(Handler.client,), daemon=True).start()
    threading.Thread(target=_prewarm, args=(Handler.client,), daemon=True).start()
    if cfg["mode"] == "ah" and not Handler.client.logged_in():
        print("Let op: nog niet ingelogd bij AH. Log in via de app-pagina.")
    port = int(os.environ.get("AH_PORT") or cfg["port"])
    print(f"Modus: {cfg['mode']}")
    print(f"Laptop:      http://localhost:{port}")
    print(f"iPad/mobiel: http://{_lan_ip()}:{port}  (zelfde wifi)")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()

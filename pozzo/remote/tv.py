"""App per le TV (LG webOS, Samsung Tizen): libreria da divano col telecomando, avvio e chiusura dei giochi sul PC.

L'app installata sulla TV (cartella tv/ del progetto) chiede solo l'indirizzo del PC e apre /tv/ servita da qui:
l'interfaccia vera arriva con Pozzo, quindi si aggiorna senza reinstallare nulla sulla TV.

Perche' un server in chiaro: le TV non permettono di installare la CA del PC (remote/certs.py), quindi l'HTTPS del
telefono verrebbe rifiutato. Per questo il server della TV (porta del telefono + 1, solo se attivato) e' piu' stretto:
  - abbinamento con lo stesso codice di 6 cifre dei telefoni; il dispositivo creato e' di tipo «tv»;
  - il token «tv» vale solo qui (il server HTTPS lo rifiuta) e apre solo libreria, copertine, avvio/chiusura;
    niente controller, mouse, microfono, schermo, download o impostazioni;
  - POST solo dalla stessa origine (o senza Origin), come per il telefono.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from fastapi import Body, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from .phone import PhoneGate, _cookie, _tr

COOKIE = "gs_tv"
ALLOWED = [
    ("GET", r"/api/library"), ("GET", r"/api/game/\d+"), ("POST", r"/api/game/\d+/play"),
    ("GET", r"/api/running"), ("POST", r"/api/running/stop"), ("POST", r"/api/running/pause"), ("POST", r"/api/running/resume"),
    ("GET", r"/img/\d+/[a-z0-9_]+"), ("GET", r"/icons/(platform|store)/[^/]+"),
    ("GET", r"/tv/api/me"), ("POST", r"/tv/api/logout"),
]
PUBLIC = [("GET", r"/tv/?"), ("GET", r"/tv/static/[\w.-]+"), ("GET", r"/tv/api/hello"), ("POST", r"/tv/api/pair"),
          ("GET", r"/api/i18n"), ("GET", r"/api/i18n/[\w-]+")]
_ALLOWED = [(m, re.compile(p + r"$")) for m, p in ALLOWED]
_PUBLIC = [(m, re.compile(p + r"$")) for m, p in PUBLIC]


class TvGate(PhoneGate):
    """Cancello del server della TV: solo dispositivi «tv», solo le rotte di ALLOWED."""

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":  # nessun WebSocket per la TV
            return await self._deny(scope, receive, send, 403, "")
        path, method = scope["path"], scope.get("method", "GET")
        method = "GET" if method == "HEAD" else method
        if method != "GET" and not self._origin_ok(scope):
            return await self._deny(scope, receive, send, 403, _tr("s.phone.badOrigin", scope.get("headers") or []))
        if any(m == method and r.match(path) for m, r in _PUBLIC):
            return await self.app(scope, receive, send)
        dev = self.hub.device_for(_cookie(scope, COOKIE))
        if not dev or dev.get("kind") != "tv":
            return await self._deny(scope, receive, send, 401, "TV non abbinata")
        if not any(m == method and r.match(path) for m, r in _ALLOWED):
            return await self._deny(scope, receive, send, 403, "Funzione non disponibile dalla TV")
        scope.setdefault("state", {})["phone_device"] = dev["id"]
        return await self.app(scope, receive, send)

    def _origin_ok(self, scope) -> bool:
        from .phone import _header
        origin = _header(scope, b"origin").lower().rstrip("/")
        return not origin or origin == f"http://{_header(scope, b'host').lower()}"


class TvServer:
    """uvicorn in chiaro sulla porta del telefono + 1."""

    def __init__(self, hub):
        self.hub, self.server, self.thread, self.error = hub, None, None, ""

    @property
    def port(self) -> int:
        return int(self.hub.conf["port"]) + 1

    def start(self, app) -> bool:
        if self.running():
            return True
        import uvicorn
        config = uvicorn.Config(TvGate(app, self.hub), host=self.hub.conf.get("host") or "0.0.0.0",  # nosec B104 - LAN voluta
                                port=self.port, log_level="warning", lifespan="off")
        self.server, self.error = uvicorn.Server(config), ""

        def run():
            try:
                self.server.run()
            except (OSError, SystemExit) as e:
                self.error = f"Porta {self.port} non disponibile ({e})"
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        for _ in range(100):
            if self.running() or self.error or not self.thread.is_alive():
                break
            time.sleep(0.1)
        if not self.running():
            self.error = self.error or f"Server della TV non avviato (porta {self.port} occupata?)"
            self.server = None
        return self.running()

    def stop(self):
        if self.server:
            self.server.should_exit = True
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=3.0)
        self.server = self.thread = None

    def running(self) -> bool:
        return bool(self.server and self.server.started)


def _tv_cookie(r: Response, token: str):
    # in chiaro: niente Secure (il browser lo scarterebbe); Strict perche' la pagina si apre sempre dalla TV stessa
    r.set_cookie(COOKIE, token, max_age=3 * 365 * 86400, httponly=True, samesite="strict", path="/")


def register(app, hub, static_dir: Path):
    """Pagine e API della TV. Sul server del PC (127.0.0.1) sono innocue; da fuori passano solo da TvGate."""
    tdir = static_dir / "tv"

    @app.get("/tv")
    @app.get("/tv/")
    def tv_index():
        return FileResponse(tdir / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/tv/static/{name}")
    def tv_static(name: str):
        p = (tdir / name).resolve()
        if name in ("i18n.js", "imgfallback.js"):  # condivisi col PC
            p = (static_dir / name).resolve()
        elif p.parent != tdir.resolve() or not p.is_file():
            raise HTTPException(404)
        return FileResponse(p, headers={"Cache-Control": "no-cache"})

    @app.get("/tv/api/hello")
    def tv_hello(request: Request):
        d = hub.device_for(request.cookies.get(COOKIE))
        # CORS aperto solo qui: l'app installata sulla TV (file://) controlla che all'indirizzo ci sia Pozzo
        return JSONResponse({"app": "pozzo", "paired": bool(d and d.get("kind") == "tv")},
                            headers={"Access-Control-Allow-Origin": "*"})

    @app.post("/tv/api/pair")
    def tv_pair(body: dict = Body(...)):
        try:
            token = hub.pair(str(body.get("code") or ""), str(body.get("name") or "TV"), as_kind="tv")
        except ValueError as e:
            raise HTTPException(403, str(e))
        r = JSONResponse({"ok": True})
        _tv_cookie(r, token)
        return r

    @app.get("/tv/api/me")
    def tv_me(request: Request):
        d = hub.device_for(request.cookies.get(COOKIE)) or {}
        return {"device": {k: v for k, v in d.items() if k != "token"}}

    @app.post("/tv/api/logout")
    def tv_logout(request: Request):
        d = hub.device_for(request.cookies.get(COOKIE))
        if d:
            hub.revoke(d["id"])
        r = Response(status_code=204)
        r.delete_cookie(COOKIE, path="/")
        return r

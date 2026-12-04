"""App per la TV (remote/tv.py, tv/): cancello del server in chiaro, abbinamento, pacchetti webOS/Tizen.

Copre: senza abbinamento solo pagine e abbinamento; il token «tv» apre libreria/avvio ma non controller o download;
il token «tv» non vale sul server HTTPS del telefono e quello del telefono non vale sulla TV; POST da altra origine
rifiutato; tv/build.py prepara le cartelle webOS e Tizen con la versione di Pozzo.

Esegui: python tests/test_tv.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import pozzo  # noqa: E402
from pozzo.remote import phone as PH, tv as TV  # noqa: E402
from test_phone_downloads import make_hub  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def clients(hub):
    app = FastAPI()
    for path in ("/api/library", "/m/api/pad"):
        app.add_api_route(path, lambda: {"ok": True})
    app.add_api_route("/api/game/{gid}/play", lambda gid: {"ok": True}, methods=["POST"])
    PH.register(app, hub, ROOT / "pozzo" / "app" / "static")
    TV.register(app, hub, ROOT / "pozzo" / "app" / "static")
    return (TestClient(TV.TvGate(app, hub), base_url="http://tv.test"),
            TestClient(PH.PhoneGate(app, hub), base_url="https://phone.test"))


def test_cancello_tv():
    hub = make_hub()
    tv, phone = clients(hub)
    assert tv.get("/tv/").status_code == 200 and tv.get("/tv/static/tv.js").status_code == 200
    h = tv.get("/tv/api/hello")
    assert h.json() == {"app": "pozzo", "paired": False} and h.headers["access-control-allow-origin"] == "*"
    assert tv.get("/api/library").status_code == 401
    # abbinamento con il codice dei telefoni: nasce un dispositivo «tv», cookie in chiaro (niente Secure)
    r = tv.post("/tv/api/pair", json={"code": hub.new_code(), "name": "LG TV"})
    sc = r.headers["set-cookie"].lower()
    assert r.status_code == 200 and "httponly" in sc and "secure" not in sc, sc
    assert [d["kind"] for d in hub.devices()] == ["tv"]
    assert tv.get("/api/library").status_code == 200
    assert tv.post("/api/game/3/play", json={}).status_code == 200
    assert tv.get("/m/api/pad").status_code == 403  # niente controller dalla TV
    assert tv.post("/api/game/3/play", json={}, headers={"Origin": "http://evil.test"}).status_code == 403
    # il token della TV (in chiaro) non vale sul server HTTPS del telefono
    token = tv.cookies.get(TV.COOKIE)
    assert phone.get("/api/library", headers={"Cookie": f"{PH.COOKIE}={token}"}).status_code == 403
    # e il token di un telefono non apre la TV
    ptoken = hub.pair(hub.new_code(), "Telefono")
    tv.cookies.clear()
    assert tv.get("/api/library", headers={"Cookie": f"{TV.COOKIE}={ptoken}"}).status_code == 401
    # codice sbagliato
    hub.new_code()
    assert tv.post("/tv/api/pair", json={"code": "x", "name": "TV"}).status_code == 403
    print("ok  TV: abbinamento col codice dei telefoni, permessi ristretti, token separati")


def test_build_pacchetti():
    with tempfile.TemporaryDirectory() as out:
        r = subprocess.run([sys.executable, str(ROOT / "tv" / "build.py"), "--out", out, "--no-package"],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr
        w, t = Path(out) / "webos", Path(out) / "tizen"
        info = json.loads((w / "appinfo.json").read_text(encoding="utf-8"))
        assert info["version"] == pozzo.__version__ and info["disableBackHistoryAPI"] is True
        assert f'version="{pozzo.__version__}"' in (t / "config.xml").read_text(encoding="utf-8")
        for d in (w, t):
            assert (d / "index.html").is_file() and (d / "shell.js").is_file()
        assert (w / "icon.png").is_file() and (w / "largeIcon.png").is_file() and (t / "icon.png").is_file()
    print("ok  TV: cartelle webOS e Tizen pronte con la versione di Pozzo")


if __name__ == "__main__":
    test_cancello_tv()
    test_build_pacchetti()

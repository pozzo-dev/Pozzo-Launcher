"""Giochi PC aggiunti a mano: titolo proposto, rinomina e rimozione per id (la griglia non conosce la chiave).

Esegui: PYTHONUTF8=1 python tests/test_manual_games.py
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pozzo.stores.manual import exe_title  # noqa: E402


def test_exe_title(tmp_path: Path):
    # file finti (niente informazioni di versione): conta la cartella, saltando quelle generiche
    for rel, want in [("Ratchet & Clank - Rift Apart/RiftApart.exe", "Ratchet & Clank - Rift Apart"),
                      ("Hollow_Knight/Binaries/Win64/hk.exe", "Hollow Knight")]:
        p = tmp_path / "x" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"MZ")
        assert exe_title(p) == want, (rel, exe_title(p))
    assert exe_title(Path("C:/Games/Win64/Doom.exe" if os.name == "nt" else "/Games/Win64/Doom.exe")) == "Doom"


def test_api(tmp_path: Path):
    from fastapi.testclient import TestClient
    from pozzo import config as C
    from pozzo.app.server import create_app
    (tmp_path / "roms").mkdir()
    (tmp_path / "config.toml").write_text('[paths]\nroms = "roms"\ncache = "cache"\n[scrape]\nsources = []\n', encoding="utf-8")
    exe = tmp_path / "Games" / "Rift Apart" / "RiftApart.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    with TestClient(create_app(C.load(tmp_path / "config.toml"))) as cl:
        def searched(title):
            """La ricerca di copertina e dati compare nella pagina Attivita' e alla fine dice cosa ha trovato."""
            import time
            end = time.time() + 90
            while cl.get("/api/manual/state").json()["busy"] and time.time() < end:
                time.sleep(0.2)
            r = next(j for j in cl.get("/api/activity").json()["jobs"] if j["id"] == "manual")
            assert r["status"] in ("done", "error") and title in r["last"], r
        assert cl.get("/api/manual/title", params={"exe": str(exe)}).json()["title"] == "Rift Apart"
        key = cl.post("/api/manual", json={"exe": str(exe), "title": "", "kind": "game"}).json()["key"]
        from pozzo.library.userdata import UserData
        ud = UserData(tmp_path / "cache" / "userdata.db")
        mine = lambda: [m["title"] for m in ud.manual_games() if m["exe"] == str(exe)]  # noqa: E731 (c'e' anche il Doom d'esempio)
        assert mine() == ["Rift Apart"]  # titolo dalla cartella, non dall'exe
        searched("Rift Apart")
        import sqlite3
        db = sqlite3.connect(tmp_path / "cache" / "library.db")
        gid = db.execute("SELECT id FROM games WHERE key=?", (key,)).fetchone()[0]
        db.close()
        r = cl.patch(f"/api/manual/{gid}", json={"title": "Ratchet & Clank: Rift Apart"})
        assert r.status_code == 200, r.text
        assert mine() == ["Ratchet & Clank: Rift Apart"]
        searched("Ratchet & Clank: Rift Apart")
        assert cl.patch(f"/api/manual/{gid}", json={"title": "  "}).status_code == 400
        assert cl.delete("/api/manual/999999").status_code == 404
        r = cl.delete(f"/api/manual/{gid}")
        assert r.status_code == 200, r.text
        assert mine() == []


if __name__ == "__main__":
    for fn in (test_exe_title, test_api):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:  # thread in background: cache.db ancora aperto su Windows
            fn(Path(d))
    print("ok")

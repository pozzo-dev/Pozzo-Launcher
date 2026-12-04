"""Test dei port PC: scelta dell'asset Windows, installazione, aggiornamento con i file dell'utente conservati,
collegamento con le ROM della libreria e copia della ROM con controllo dell'hash. Nessuna rete.

Esegui: python tests/test_ports.py
"""
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from pozzo import config  # noqa: E402
from pozzo import ports as PT  # noqa: E402
from pozzo.app.server import create_app  # noqa: E402
from pozzo.cache import Cache  # noqa: E402
from pozzo.library.build import build  # noqa: E402

ROM = b"N64ROM" * 2000
_REAL_FETCH = PT._fetch_catalog  # altri test la sostituiscono (pytest li esegue nello stesso processo)
_REAL_RELEASES = PT.releases


def _fresh(cl, force: bool = True) -> dict:
    """«↻ Aggiorna» (o prima apertura): il catalogo si scarica in background, mai dentro la richiesta; si aspetta la fine."""
    cl.get("/api/ports" + ("?force=1" if force else ""))
    while cl.get("/api/ports/refreshing").json()["refreshing"]:
        time.sleep(0.05)
    return cl.get("/api/ports").json()


def test_assets():
    names = ["Game-linux-x64.tar.gz", "Game-macos.dmg", "Game-windows-arm64.zip", "Game-windows-x64.zip",
             "Game-win32.zip", "Game.pdb.zip", "Game-windows-x64.zip.sha256", "Game-android.apk", "Game-setup.exe",
             "Game-source.zip", "Game-dedicated-win64.zip"]
    assets = [{"name": n, "url": n, "size": 0} for n in names]
    assert [a["name"] for a in assets if PT.is_windows_asset(a["name"])] == [
        "Game-windows-arm64.zip", "Game-windows-x64.zip", "Game-win32.zip", "Game-setup.exe"]
    assert PT.pick_asset(assets)["name"] == "Game-windows-x64.zip", "x64 e zip prima di tutto"
    assert PT.pick_asset(assets, "win32")["name"] == "Game-win32.zip", "filtro del catalogo (releaseAssetFilter)"
    assert not PT.is_windows_asset("Studios-BIOS-PortMaster.zip") and PT.is_windows_asset("BIOS-tools.zip")
    rels = [{"tag": "v2-beta", "prerelease": True, "url": "", "assets": assets},
            {"tag": "v1", "prerelease": False, "url": "", "assets": assets}]
    assert PT.pick_release(rels)[0]["tag"] == "v1", "prima la release stabile"
    assert PT.platform_of("gcn") == "gc" and PT.platform_of("n64") == "n64" and PT.platform_of("pc") is None
    print("ok  asset Windows scelto come Quiver (x64, zip, niente simboli/altri sistemi)")


def _zip(files: dict) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return b.getvalue()


def test_rom_negli_store():
    """ROM non posseduta ma presente in uno store online della stessa console: la si propone da scaricare."""
    entry = {"name": "Ship of Harkinian", "consoles": ["n64"], "games": [{"title": "The Legend of Zelda: Ocarina of Time"}]}
    oot = {"id": 7, "title": "The Legend of Zelda: Ocarina of Time", "platform": PT.platform_of("n64"), "store": "online"}
    other = {**oot, "id": 8, "platform": "psx"}
    games = [oot, other, {"id": 9, "title": "Mario", "platform": oot["platform"], "store": "online"}]
    assert PT.roms_for(entry, PT.rom_index(games)) == []                       # non e' una ROM posseduta
    assert PT.roms_for(entry, PT.rom_index(games, online=True)) == [oot]       # solo stessa console e titolo
    print("ok  ROM dei port cercata anche negli store online")


def test_install_update_rom(tmp: Path):
    (tmp / "roms" / "n64").mkdir(parents=True)
    (tmp / "roms" / "n64" / "Snow Game (USA).z64").write_bytes(ROM)
    (tmp / "config.toml").write_text('[paths]\nroms = "roms"\ncache = "cache"\n[scrape]\nsources = []\n', encoding="utf-8")
    cfg = config.load(tmp / "config.toml")
    build(cfg, log=lambda *a: None)
    sha = hashlib.sha1(ROM).hexdigest()
    entry = {"slug": "snow-recomp", "name": "Snow Game", "consoles": ["n64"], "supportedOS": ["windows"],
             "games": [{"title": "Snow Game"}], "lastReleaseVersion": "1.0", "libraryArt": {},
             "developer": {"name": "Dev"}, "description": "Port nativo",
             "launcher": {"folderName": "SnowRecomp", "filesToAdd": ["portable.txt"],
                          "preferredExecutables": {"windows": ["snow.exe"]},
                          "setupFiles": [{"id": "rom", "label": "rom", "destination": "rom.z64", "extensions": ["z64"],
                                          "accepted": [{"algo": "sha1", "label": "US", "value": sha}]}]}}
    c = Cache(cfg.cache)
    c.kv_set("ports:catalog", {"time": time.time(), "items": [entry]})
    c.kv_set("ports:app:snow-recomp", {"entry": entry, "project": {"provider": "github", "repository": "dev/snow"}})
    c.close()
    release = {"v": "1.0"}
    builds = {"1.0": _zip({"SnowRecomp/snow.exe": "exe1", "SnowRecomp/crashpad_handler.exe": "x", "SnowRecomp/data.bin": "d1"}),
              "2.0": _zip({"SnowRecomp/snow.exe": "exe2", "SnowRecomp/data.bin": "d2"})}
    PT.releases = lambda provider, repo, token="": [{"tag": release["v"], "prerelease": False, "url": "u",
                                                     "assets": [{"name": "Snow-windows-x64.zip", "url": "z", "size": 0}]}]
    PT.catalog_releases = lambda cache, slug: []  # niente rete: nessuna release «verificata» da confrontare
    PT._fetch_catalog = lambda progress=None: [entry]  # «↻ Aggiorna» rilegge il catalogo: niente rete nei test
    PT._download = lambda url, dest, progress=None, token="": Path(dest).write_bytes(builds[release["v"]])

    app = create_app(cfg)
    with TestClient(app) as cl:
        d = _fresh(cl, False)
        it = d["items"][0]
        assert it["roms"] and it["roms"][0]["title"] == "Snow Game" and not it["installed"], it
        assert it["type"] == "port", it  # il catalogo puo' avere anche giochi ed emulatori
        rom_game = it["roms"][0]["id"]
        assert cl.get(f"/api/game/{rom_game}").json()["ports"] == [{"slug": "snow-recomp", "name": "Snow Game"}]
        print("ok  catalogo: il port riconosce la ROM della libreria e la scheda della ROM mostra il port")

        def wait():
            for _ in range(200):
                j = cl.get("/api/ports/job").json()
                if j["status"] != "running":
                    return j
                time.sleep(0.05)
        assert cl.post("/api/ports/install", json={"slug": "snow-recomp"}).status_code == 200
        j = wait()
        assert j["status"] == "done", j
        folder = PT.ports_dir(cfg) / "SnowRecomp"
        assert (folder / "snow.exe").read_text() == "exe1" and (folder / "portable.txt").exists(), "cartella appiattita + portable.txt"
        assert (folder / "rom.z64").read_bytes() == ROM, "ROM compatibile copiata automaticamente dopo il download"
        m = cl.get("/api/ports/snow-recomp").json()
        assert m["exe"] == "snow.exe" and m["candidates"] == ["snow.exe"], m  # crashpad_handler scartato
        for _ in range(400):
            if cl.get("/api/stores/refresh").json()["status"] != "running":
                break
            time.sleep(0.05)
        gid = cl.get("/api/ports").json()["items"][0]["installed"]["game_id"]
        g = cl.get(f"/api/game/{gid}").json()
        assert g["store"] == "ports" and g["installed"] and g["platform"] == "windows", g
        print("ok  installazione: release Windows estratta in Ports\\SnowRecomp, eseguibile scelto, gioco PC in libreria")

        assert cl.post(f"/api/game/{gid}/play", json={}).json() == {"ask": "window"}, "senza scelta salvata si chiede"
        assert cl.post("/api/ports/snow-recomp/play", json={}).json() == {"ask": "window"}
        assert PT.window_mode(cfg, "snow-recomp", {"window": "borderless"}) == "borderless"
        assert PT.window_mode(cfg, "snow-recomp", {}) is None, "senza «ricorda» non si salva"
        assert PT.window_mode(cfg, "snow-recomp", {"window": "windowed", "remember": True}) == "windowed"
        assert PT.window_mode(cfg, "snow-recomp", {}) == "windowed"
        assert cl.post("/api/ports/snow-recomp/window", json={"window": "boh"}).status_code == 400
        assert cl.post("/api/ports/snow-recomp/window", json={"window": ""}).status_code == 200
        assert cl.get("/api/ports/snow-recomp").json().get("window") is None
        print("ok  finestra all'avvio: si chiede, «ricorda» la salva nel manifesto, il menu la cambia")

        r = cl.post("/api/ports/snow-recomp/rom", json={"id": "rom"})
        assert r.status_code == 200 and (folder / "rom.z64").read_bytes() == ROM, r.text
        print("ok  prima configurazione: ROM della libreria copiata dopo il controllo dell'hash")
        bad = folder.parent / "altra.z64"
        bad.write_bytes(b"x" * 64)
        r = cl.post("/api/ports/snow-recomp/rom", json={"id": "rom", "path": str(bad)})
        assert r.status_code == 400 and (folder / "rom.z64").read_bytes() == ROM, r.text
        print("ok  ROM scelta a mano: hash sbagliato rifiutato, la copia buona resta")

        (folder / "save" / "slot1.sav").parent.mkdir()
        (folder / "save" / "slot1.sav").write_text("partita")
        release["v"] = "2.0"
        d = _fresh(cl)
        assert d["items"][0]["installed"]["update"] and d["items"][0]["installed"]["latest"] == "2.0", d["items"][0]
        cl.post("/api/ports/snow-recomp/update", json={})
        assert wait()["status"] == "done"
        assert (folder / "snow.exe").read_text() == "exe2" and not (folder / "crashpad_handler.exe").exists()
        assert (folder / "save" / "slot1.sav").read_text() == "partita" and (folder / "rom.z64").exists(), "file dell'utente conservati"
        assert (PT.ports_dir(cfg) / ".backup" / "SnowRecomp@1.0" / "snow.exe").read_text() == "exe1", "copia di sicurezza"
        assert not cl.get("/api/ports").json()["items"][0]["installed"]["update"]
        print("ok  aggiornamento: copia di sicurezza, salvataggi e ROM conservati, file vecchi tolti")

        man = PT.read_manifest(folder)
        assert {p.relative_to(folder).as_posix() for p in PT.user_files(folder, man)} == {"save/slot1.sav", "rom.z64"}
        sv = cl.get(f"/api/game/{gid}/saves").json()
        assert sv["supported"] and len(sv["paths"]) == 2, sv
        assert cl.post(f"/api/game/{gid}/saves").status_code == 200, "backup dei salvataggi del port"
        release["v"] = "3.0"
        builds["3.0"] = builds["2.0"]
        cl.post("/api/ports/snow-recomp/skip", json={"version": "3.0"})
        assert not _fresh(cl)["items"][0]["installed"]["update"], "versione saltata"
        print("ok  «salta questa versione»; salvataggi del port = file non della release")

        # torna alla versione tenuta: i salvataggi di adesso la seguono, resta bloccata (niente aggiornamento)
        (folder / "save" / "slot1.sav").write_text("partita 2")
        v = cl.get("/api/ports/snow-recomp/versions").json()
        assert v["kept"] == ["1.0"] and v["current"] == "2.0", v
        assert cl.post("/api/ports/snow-recomp/rollback", json={"version": "1.0"}).status_code == 200
        assert wait()["status"] == "done"
        assert (folder / "snow.exe").read_text() == "exe1" and (folder / "save" / "slot1.sav").read_text() == "partita 2"
        it = _fresh(cl)["items"][0]["installed"]
        assert it["version"] == "1.0" and it["pin"] == "1.0" and not it["update"], it
        assert cl.post("/api/ports/snow-recomp/prefs", json={"pin": None, "auto": False}).status_code == 200
        it = _fresh(cl)["items"][0]["installed"]
        assert it["update"] and it["auto"] is False, it
        assert PT.update_all(cfg, Cache(cfg.cache), default=True) == [], "auto spento per questo port"
        print("ok  versioni tenute: ritorno a 1.0 con i salvataggi, bloccata, sblocco e auto-aggiornamento per port")

    try:
        PT._inside(folder, "../fuori.txt")
        raise AssertionError("percorso fuori dalla cartella accettato")
    except ValueError:
        pass
    z = tmp / "rom.zip"
    z.write_bytes(_zip({"readme.txt": "x", "Snow Game (USA).z64": ROM}))
    sf = entry["launcher"]["setupFiles"][0]
    assert PT.find_rom(sf, [z]) == (z, "Snow Game (USA).z64"), "ROM dentro uno zip"
    assert PT.find_rom({**sf, "accepted": [{"algo": "sha1", "value": "00"}]}, [z]) is None
    print("ok  ROM trovata anche negli zip; percorsi fuori dal port rifiutati")


def test_checksum_e_repository(tmp: Path):
    """Lo SHA-256 della release del catalogo verifica il download (un file diverso viene rifiutato) e
    «gitlab:utente/progetto» (o un indirizzo completo) diventa provider + repository."""
    (tmp / "roms").mkdir()
    (tmp / "config.toml").write_text('[paths]\nroms = "roms"\ncache = "cache"\n[scrape]\nsources = []\n', encoding="utf-8")
    cfg = config.load(tmp / "config.toml")
    data = _zip({"App/app.exe": "exe"})
    good = hashlib.sha256(data).hexdigest()
    saved = (PT._download, PT.catalog_releases)
    PT._download = lambda url, dest, progress=None, token="": Path(dest).write_bytes(data)
    try:
        # stessa release di GitHub, ma il catalogo Quiver ne dichiara il checksum
        PT.catalog_releases = lambda cache, slug: [
            {"tag": "v1.0", "prerelease": False, "url": "", "released": 1,
             "assets": [{"name": "App-windows-x64.zip", "url": "z", "size": 0, "sum": good}]}]
        assert PT.verified_asset(None, "app", "V1.0")["sum"] == good, "tag «V1.0» e «v1.0» sono la stessa release"
        assert PT.verified_asset(None, "app", "v9") is None
        asset = PT.verified_asset(None, "app", "v1.0")
        man = PT.deploy(cfg, "App", {"slug": "app", "name": "App", "files_to_add": [], "preferred": []},
                        {"tag": "v1.0", "url": "u"}, asset, say=lambda m: None)
        assert man["sha256"] == good and PT.read_manifest(PT.ports_dir(cfg) / "App")["sha256"] == good
        try:
            PT.deploy(cfg, "Rotto", {"slug": "rotto", "name": "Rotto", "files_to_add": [], "preferred": []},
                      {"tag": "v1.0", "url": "u"}, {**asset, "sum": "0" * 64}, say=lambda m: None)
            raise AssertionError("doveva rifiutare un file con il checksum sbagliato")
        except RuntimeError as e:
            assert "checksum" in str(e), e
        assert not (PT.ports_dir(cfg) / "Rotto").exists()
    finally:
        PT._download, PT.catalog_releases = saved
    assert PT.split_repo("utente/progetto") == ("github", "utente/progetto")
    assert PT.split_repo("gitlab:gruppo/sottogruppo/progetto") == ("gitlab", "gruppo/sottogruppo/progetto")
    assert PT.split_repo("https://github.com/a/b.git") == ("github", "a/b")
    assert PT.split_repo("https://gitlab.com/a/b") == ("gitlab", "a/b")
    try:
        PT.split_repo("non un repository")
        raise AssertionError("repository non valido accettato")
    except ValueError:
        pass
    print("ok  SHA-256 della release verificato (file diverso rifiutato) e repository GitLab/GitHub riconosciuti")


def test_catalogo_irraggiungibile_niente_loop(tmp: Path):
    (tmp / "config.toml").write_text('[paths]\nroms = "roms"\ncache = "cache"\n[scrape]\nsources = []\n', encoding="utf-8")
    cfg = config.load(tmp / "config.toml")
    c = Cache(cfg.cache)
    c.kv_set("ports:catalog", {"v": PT.CATALOG_V, "time": 0, "items": [{"slug": "x", "supportedOS": ["windows"]}]})  # scaduto
    c.close()
    PT._MEM.clear()
    old, calls = PT._fetch_catalog, []

    def boom(progress=None):
        calls.append(1)
        raise PT.httpx.ConnectError("offline")
    PT._fetch_catalog = boom
    try:
        with TestClient(create_app(cfg)) as cl:
            cl.get("/api/ports")  # catalogo scaduto: parte l'aggiornamento in background (puo' finire prima della risposta)
            for _ in range(200):
                if calls and not cl.get("/api/ports/refreshing").json()["refreshing"]:
                    break
                time.sleep(0.05)
            # la pagina rilegge il catalogo a fine aggiornamento: non deve ripartire subito (prima si ridisegnava in loop)
            assert not cl.get("/api/ports").json()["refreshing"]
            time.sleep(0.2)
            assert len(calls) == 1, calls
    finally:
        PT._fetch_catalog = old
        PT._MEM.clear()
    print("ok  catalogo non scaricabile: un solo tentativo in background, niente ridisegno continuo della pagina")


def test_paginazione_catalogo():
    """Pagina 1 senza cursore (l'API risponde 400 a cursor vuoto), pagine unite, pagina lenta ritentata, poi l'altro host."""
    old, seen = PT._get, []
    pages = {"": {"items": [{"slug": "a"}], "nextCursor": "c2"}, "c2": {"items": [{"slug": "b"}], "nextCursor": "c3"},
             "c3": {"items": [{"slug": "c"}], "isDone": True}}

    def fake(url, params=None, token="", timeout=20):
        seen.append((url.split("/api")[0], dict(params)))
        if "cursor" in params and not params["cursor"]:
            raise AssertionError("cursore vuoto inviato")
        if url.startswith(PT.API[0]) and params.get("cursor") == "c3":
            raise PT.httpx.ReadTimeout("lenta")  # primo host: la pagina 3 non arriva nemmeno ritentata
        return pages[params.get("cursor", "")]
    PT._get = fake
    try:
        prog = []
        assert [i["slug"] for i in _REAL_FETCH(lambda n, items: prog.append(n))] == ["a", "b", "c"]
        assert "cursor" not in seen[0][1]
        assert sum(1 for h, p in seen if h == PT.API[0].split("/api")[0] and p.get("cursor") == "c3") == 2  # ritentata
        assert any(h == PT.API[1].split("/api")[0] for h, _ in seen) and prog[-1] == 3
    finally:
        PT._get = old
    print("ok  catalogo: niente cursore vuoto, pagine unite, pagina lenta ritentata e poi l'altro host")


def test_rom_n64_ordini(tmp: Path):
    """Una ROM .v64/.n64 vale come la .z64 richiesta (stesso hash dopo la conversione) e si copia in ordine z64."""
    import array
    z = bytearray(0x1000)
    z[0:4] = bytes([0x80, 0x37, 0x12, 0x40])
    z[0x20:0x2A] = b"SNOW GAME "
    z[0x3B:0x3F] = b"NSGE"
    z = bytes(z)
    sha = hashlib.sha1(z).hexdigest()
    sf = {"destination": "rom.z64", "extensions": ["z64"], "accepted": [{"algo": "sha1", "value": sha}, {"algo": "crc32", "value": "0"}]}
    for kind, code in (("v64", "H"), ("n64", "I")):
        a = array.array(code, z)
        a.byteswap()
        src = tmp / f"gioco.{kind}"
        src.write_bytes(a.tobytes())
        assert PT.n64_info(src.read_bytes()) == {"name": "SNOW GAME", "id": "NSGE"}
        hit = PT.find_rom(sf, [src])
        assert hit == (src, ""), (kind, hit)
        out = PT.setup_rom(tmp / "port", sf, *hit)
        assert out.read_bytes() == z and src.read_bytes() == a.tobytes(), "convertita, originale intatto"
        zp = tmp / f"gioco_{kind}.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr(f"gioco.{kind}", a.tobytes())
        assert PT.find_rom(sf, [zp]) == (zp, f"gioco.{kind}") and PT.setup_rom(tmp / "port", sf, zp, f"gioco.{kind}").read_bytes() == z
    crc = {"accepted": [{"algo": "crc32", "value": f"{zlib.crc32(z) & 0xFFFFFFFF:08x}"}]}
    assert PT.find_rom(crc, [tmp / "gioco.n64"]), "anche il CRC32 (i recomp lo indicano spesso)"
    print("ok  ROM N64 v64/n64: stesso hash della z64, convertita nella copia, CRC32 accettato")


def test_catalogo_locale_senza_doppioni(tmp: Path):
    """Lista curata + cataloghi dell'utente uniti a Quiver: lo stesso progetto compare una volta sola."""
    (tmp / "config.toml").write_text('[paths]\nroms = "roms"\ncache = "cache"\n[scrape]\nsources = []\n', encoding="utf-8")
    cfg = config.load(tmp / "config.toml")
    PT._MEM.clear()
    cur = {e["slug"]: e for e in PT.local_entries(cfg)}
    assert "pozzo-zelda64recomp" in cur and cur["pozzo-2ship"]["pozzo"]["kind"] == "decomp"
    assert cur["pozzo-zelda64recomp"]["pozzo"]["setup"] == "in-app" and cur["pozzo-zelda64recomp"]["pozzo"]["kind"] == "recomp"
    cats = PT.ports_dir(cfg) / "catalogs"
    cats.mkdir()
    (cats / "rotto.json").write_text("{non json", encoding="utf-8")
    (cats / "mio.json").write_text(json.dumps({"items": [
        {"slug": "mio-gioco", "name": "Mio Gioco", "consoles": ["snes"], "project": {"provider": "github", "repository": "io/mio"}},
        {"slug": "pozzo-zelda3", "name": "Zelda 3 (mio)", "consoles": ["snes"], "project": {"provider": "github", "repository": "io/z3"}},
        {"slug": "senza-repo", "name": "X"},
        {"slug": "altro-fork", "name": "Altro gioco", "consoles": ["n64"], "distinct": True,
         "project": {"provider": "github", "repository": "io/altro-fork"}}]}), encoding="utf-8")
    quiver = {"time": 1, "items": [{"slug": "2ship2harkinian", "name": "2 Ship 2 Harkinian", "consoles": ["n64"], "launcher": {}},
                                  {"slug": "altro", "name": "Altro gioco", "consoles": ["n64"]}]}
    items = PT.with_local(cfg, quiver)["items"]
    slugs = [i["slug"] for i in items]
    assert "pozzo-2ship" not in slugs and len(slugs) == len(set(slugs)), "stesso progetto: una sola scheda"
    assert "altro-fork" in slugs and "pozzo" not in next(i for i in items if i["slug"] == "altro"), \
        "distinct: repository diverso, stesso nome = un altro progetto, non si fonde"
    assert any(e["slug"].startswith("pozzo-x-") for e in PT.local_entries(cfg)), "port dalle altre liste"
    two = next(i for i in items if i["slug"] == "2ship2harkinian")
    assert two["pozzo"]["kind"] == "decomp" and two["pozzo"]["repository"] == "HarbourMasters/2ship2harkinian"
    assert "mio-gioco" in slugs and "senza-repo" not in slugs
    assert next(i for i in items if i["slug"] == "pozzo-zelda3")["name"] == "Zelda 3 (mio)", "vince il catalogo dell'utente"
    assert PT.with_local(cfg, quiver) is PT.with_local(cfg, quiver), "unione in memoria finche' nulla cambia"
    PT._MEM.clear()
    print("ok  lista curata e cataloghi dell'utente: niente doppioni con Quiver, file rotto saltato, vince l'utente")


def test_token_per_provider():
    """Ogni provider riceve il suo token, nel formato della sua API; GitHub non riceve quello degli altri."""
    seen = []

    class R:
        status_code, headers = 200, {}

        def raise_for_status(self):
            pass

        def json(self):
            return []
    old = PT.httpx.get
    PT.httpx.get = lambda url, **k: seen.append((url, k["headers"])) or R()
    try:
        toks = {"github": "GH", "gitlab": "GL", "forgejo": "FJ"}
        _REAL_RELEASES("gitlab", "a/b", toks)
        _REAL_RELEASES("codeberg", "a/b", toks)
        _REAL_RELEASES("https://git.example.org/api/v1", "a/b", toks)
        _REAL_RELEASES("github", "a/b", toks)
        _REAL_RELEASES("gitlab", "a/b", "GH")  # solo il token di GitHub (chiamanti vecchi): a GitLab non va
    finally:
        PT.httpx.get = old
    h = [x[1] for x in seen]
    assert h[0].get("PRIVATE-TOKEN") == "GL" and "Authorization" not in h[0]
    assert h[1].get("Authorization") == "token FJ" and h[2].get("Authorization") == "token FJ"
    assert h[3].get("Authorization") == "Bearer GH" and "PRIVATE-TOKEN" not in h[4] and "Authorization" not in h[4]
    print("ok  token per provider: GitLab, Codeberg/Forgejo e GitHub ognuno col suo")


def test_versione_catalogo_risparmia_github(tmp: Path):
    """Versione del catalogo uguale a quella dell'installazione: nessuna chiamata a GitHub e nessun aggiornamento
    inventato; versione cambiata: si legge la release vera."""
    c = Cache(tmp / "cache")
    PT._MEM.clear()
    c.kv_set("ports:catalog", {"v": PT.CATALOG_V, "time": 5, "items": [{"slug": "x", "lastReleaseVersion": "1.0"}]})
    man = {"slug": "x", "repository": "a/x", "version": "v1.0", "catalog_version": "1.0", "release_url": "u"}
    calls, old = [], PT.releases
    PT.releases = lambda *a, **k: calls.append(1) or [{"tag": "v1.1", "prerelease": False, "url": "u2",
                                                       "assets": [{"name": "x-windows-x64.zip", "url": "z"}]}]
    try:
        assert not PT.update_info(c, man)["update"] and not calls, "catalogo invariato: niente rete"
        c.kv_set("ports:catalog", {"v": PT.CATALOG_V, "time": 6, "items": [{"slug": "x", "lastReleaseVersion": "1.1"}]})
        PT._MEM.clear()
        info = PT.update_info(c, man)
        assert calls == [1] and info["update"] and info["latest"] == "v1.1", info
        c.kv_set("ports:catalog", {"v": PT.CATALOG_V, "time": 7, "items": [{"slug": "x", "lastReleaseVersion": "1.0"}]})
        PT._MEM.clear()
        assert PT.update_info(c, man)["update"], "un aggiornamento gia' visto resta visibile"
    finally:
        PT.releases = old
        PT._MEM.clear()
        c.close()
    print("ok  versione del catalogo: GitHub interrogato solo quando cambia, mai aggiornamenti inventati")


def test_copia_vecchia_senza_versione(tmp: Path):
    """Le copie fatte prima delle versioni (Ports\.backup\<cartella>) si possono ripristinare."""
    (tmp / "config.toml").write_text('[paths]\nroms = "roms"\ncache = "cache"\n[scrape]\nsources = []\n', encoding="utf-8")
    cfg = config.load(tmp / "config.toml")
    folder, old = PT.ports_dir(cfg) / "Foo", PT.ports_dir(cfg) / ".backup" / "Foo"
    for d, v, exe in ((folder, "1.0", "nuovo"), (old, "0.9", "vecchio")):
        d.mkdir(parents=True)
        (d / "foo.exe").write_text(exe)
        PT.write_manifest(d, {"slug": "foo", "name": "Foo", "version": v, "files": ["foo.exe"], "exe": "foo.exe"})
    (folder / "save.dat").write_text("mio")
    assert PT.versions_kept(cfg, "foo") == ["0.9"]
    PT.rollback(cfg, "foo", "0.9", say=lambda m: None)
    assert (folder / "foo.exe").read_text() == "vecchio" and (folder / "save.dat").read_text() == "mio"
    assert PT.read_manifest(folder)["pin"] == "0.9" and PT.versions_kept(cfg, "foo") == ["1.0"]
    print("ok  copia vecchia senza versione: elencata e ripristinabile, salvataggi conservati")

def test_aggiorna_da_solo(tmp: Path):
    """«Aggiorna da solo» installa solo le voci con una versione nuova (quelle saltate restano ferme)."""
    (tmp / "roms").mkdir()
    (tmp / "config.toml").write_text('[paths]\nroms = "roms"\ncache = "cache"\n[scrape]\nsources = []\n', encoding="utf-8")
    cfg = config.load(tmp / "config.toml")
    data = _zip({"App/app.exe": "exe"})
    saved = (PT._download, PT.update_info, PT.install)
    PT._download = lambda url, dest, progress=None, token="": Path(dest).write_bytes(data)
    try:
        for slug in ("uno", "due"):
            PT.deploy(cfg, "App-" + slug, {"slug": slug, "name": slug, "files_to_add": [], "preferred": []},
                      {"tag": "1.0", "url": "u"}, {"name": "App-windows-x64.zip", "url": "z", "size": 0},
                      say=lambda m: None)
        PT.update_info = lambda cache, m, token="", force=False, offline=False: {
            "latest": "2.0", "update": m["slug"] != "due"}  # «due» ha la versione saltata
        calls = []
        PT.install = lambda cfg, cache, slug, progress=None, say=print: calls.append(slug) or {"slug": slug}
        assert PT.update_all(cfg, None, say=lambda m: None) == ["uno"], calls
    finally:
        PT._download, PT.update_info, PT.install = saved
    print("ok  aggiornamento automatico: solo le voci da aggiornare, quella saltata resta ferma")


def test_estrazione_7z(tmp: Path):
    """Stesso estrattore dei download (downloads/extract.py): errore chiaro, cartella unica portata su, niente
    file fuori dalla cartella di destinazione."""
    arc = tmp / "finto.7z"
    arc.write_bytes(b"non e' un archivio 7z")
    try:
        PT._extract(arc, tmp / "uno", "finto.7z")
        raise AssertionError("doveva rifiutare un archivio non estraibile")
    except RuntimeError as e:
        assert "finto.7z" in str(e), e
    assert not (tmp / "uno").exists() and not (tmp / "uno.estrazione").exists(), "niente avanzi dopo l'errore"
    with zipfile.ZipFile(tmp / "vero.zip", "w") as z:
        z.writestr("game.exe", "x")
    PT._extract(tmp / "vero.zip", tmp / "due", "vero.zip")
    assert (tmp / "due" / "game.exe").is_file()
    with zipfile.ZipFile(tmp / "cartella.zip", "w") as z:  # una sola cartella dentro: il contenuto sale di un livello
        z.writestr("Port-1.0/game.exe", "x")
        z.writestr("Port-1.0/data/a.bin", "x")
    PT._extract(tmp / "cartella.zip", tmp / "tre", "cartella.zip")
    assert (tmp / "tre" / "game.exe").is_file() and (tmp / "tre" / "data" / "a.bin").is_file()
    with zipfile.ZipFile(tmp / "cattivo.zip", "w") as z:
        z.writestr("../../fuori.txt", "x")
        z.writestr("game.exe", "x")
    PT._extract(tmp / "cattivo.zip", tmp / "sub" / "quattro", "cattivo.zip")
    assert (tmp / "sub" / "quattro" / "game.exe").is_file()
    assert not list(tmp.rglob("fuori.txt")) and not (tmp.parent / "fuori.txt").exists(), "percorso fuori cartella scartato"
    print("ok  estrazione: sandbox dei download, cartella unica portata su, errore chiaro")


def test_percorso_breve(tmp: Path):
    """Un port che compila dentro la propria cartella (SMS Launcher) non sta in un percorso lungo: si installa
    in una cartella breve, e quello gia' installato si sposta conservando salvataggi e impostazioni."""
    if sys.platform != "win32":  # il limite di lunghezza dei percorsi esiste solo su Windows (ports.path_problem)
        return
    (tmp / "roms").mkdir()
    (tmp / "config.toml").write_text('[paths]\nroms = "roms"\ncache = "cache"\n[scrape]\nsources = []\n', encoding="utf-8")
    cfg = config.load(tmp / "config.toml")
    long_dir = tmp / ("cartella-dei-port-molto-lunga-" + "x" * 40)
    breve = tmp / "breve"
    saved = (PT.ports_dir, PT.short_dir)
    PT.ports_dir = lambda cfg_: (long_dir.mkdir(parents=True, exist_ok=True) or long_dir)
    PT.short_dir = lambda cfg_: (breve.mkdir(parents=True, exist_ok=True) or breve)
    try:
        man = {"slug": "sms", "repository": "chasem-dev/sms-launcher", "folder": str(long_dir / "SMSLauncher")}
        assert PT.path_problem(cfg, {**man, "folder": str(breve / "SMSLauncher")}) is None, "percorso corto: nessun problema"
        p = PT.path_problem(cfg, man)
        assert p and p["folder"] == man["folder"] and p["limit"] == 70 and p["short"] == str(breve / "SMSLauncher"), p
        assert PT.path_problem(cfg, {**man, "repository": "altro/progetto"}) is None, "solo i port con un limite noto"
        assert PT._target(cfg, "SMSLauncher", "sms", "chasem-dev/sms-launcher") == breve / "SMSLauncher", "installazione diretta nella cartella breve"
        assert PT._target(cfg, "Altro", "altro", "altro/progetto") == long_dir.resolve() / "Altro", "gli altri port restano nella cartella dei port"
        assert "port_links" not in cfg.app or "sms" not in (cfg.app.get("port_links") or {})
        # quello gia' installato si sposta dall'API (in background, come le installazioni), con i file dell'utente
        (long_dir / "SMSLauncher").mkdir(parents=True)
        (long_dir / "SMSLauncher" / "sms.exe").write_text("exe")
        (long_dir / "SMSLauncher" / ".pozzo-port.json").write_text(
            '{"slug": "sms", "name": "SMS", "repository": "chasem-dev/sms-launcher", "files": ["sms.exe"]}',
            encoding="utf-8")
        (long_dir / "SMSLauncher" / "SMS-Launcher-Portable").mkdir()
        (long_dir / "SMSLauncher" / "SMS-Launcher-Portable" / "preferences.json").write_text("{}")
        app = create_app(cfg)
        with TestClient(app) as cl:
            assert cl.get("/api/ports/sms").json()["path"]["limit"] == 70, "la scheda del port mostra il problema"
            assert cl.post("/api/ports/sms/short-path").status_code == 200
            for _ in range(200):
                j = cl.get("/api/ports/job").json()
                if j["status"] != "running":
                    break
                time.sleep(0.05)
            assert j["status"] == "done", j
            assert not cl.get("/api/ports/sms").json()["path"], "dopo lo spostamento il percorso va bene"
        assert (breve / "SMSLauncher" / "sms.exe").is_file(), "eseguibile copiato"
        assert (breve / "SMSLauncher" / "SMS-Launcher-Portable" / "preferences.json").is_file(), "impostazioni del launcher copiate"
        assert not (long_dir / "SMSLauncher").exists(), "la cartella lunga non resta in giro"
        assert any((long_dir / ".backup").glob("SMSLauncher-percorso-lungo/sms.exe")), "copia di sicurezza dell'originale"
        assert PT.all_installed(cfg)["sms"]["folder"] == str(breve / "SMSLauncher"), "la libreria usa la cartella nuova"
        assert PT._target(cfg, "SMSLauncher", "sms", "chasem-dev/sms-launcher") == breve / "SMSLauncher", "gli aggiornamenti restano nella cartella breve"
        assert PT.path_problem(cfg, PT.all_installed(cfg)["sms"]) is None
        PT.uninstall(cfg, "sms")
        assert not (breve / "SMSLauncher").exists(), "disinstallando un port spostato si libera anche il disco"
        assert "sms" not in (cfg.app.get("port_links") or {})
    finally:
        PT.ports_dir, PT.short_dir = saved
    print("ok  percorso lungo: rilevato, spostato in una cartella breve con i dati, libreria aggiornata")


if __name__ == "__main__":

    test_assets()
    test_rom_negli_store()
    test_paginazione_catalogo()
    test_token_per_provider()
    for fn in (test_versione_catalogo_risparmia_github, test_copia_vecchia_senza_versione):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            fn(Path(t))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        test_catalogo_locale_senza_doppioni(Path(t))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        test_rom_n64_ordini(Path(t))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        test_estrazione_7z(Path(t))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        test_checksum_e_repository(Path(t))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        test_catalogo_irraggiungibile_niente_loop(Path(t))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        test_aggiorna_da_solo(Path(t))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        test_install_update_rom(Path(t))
    if sys.platform == "win32":  # il limite dei percorsi lunghi vale solo su Windows (path_problem)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            test_percorso_breve(Path(t))
    print("TUTTI I TEST OK")

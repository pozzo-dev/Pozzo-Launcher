"""Port e app PC: ricompilazioni e decomp di giochi console (Zelda64Recomp, Ship of Harkinian, sm64 port...)
piu' i giochi e gli emulatori del catalogo che si distribuiscono con le release di GitHub/GitLab.

Catalogo dall'API pubblica di Quiver Launcher (https://github.com/tgeorgiadis/quiver-launcher, MIT), in cache 24 ore;
installazione dalle release GitHub/GitLab/Codeberg nella cartella Ports\\<folderName>.

Ogni voce installata ha un manifesto (.pozzo-port.json) nella sua cartella: e' l'unica fonte di verita'
(versione, eseguibile scelto, versione saltata, file della release, mod), quindi resta valido anche se si
reinstalla l'app. I file della cartella che NON vengono dalla release sono dell'utente (salvataggi, configurazione,
mod): si conservano negli aggiornamenti e finiscono nel backup dei salvataggi.

Le release del catalogo portano il checksum SHA-256 di ogni file (come le release «verificate» di Quiver): il
download viene rifiutato se non corrisponde. Per le release lette da GitHub si usa il `digest` dell'asset, quando c'e'.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
import zlib
from glob import escape as glob_escape
from pathlib import Path
from urllib.parse import quote

import httpx
import logging

from . import __version__
from . import config as C
from . import platforms as P
from . import mods as M
from .matching import normalize
from .mods import _inside, _sha256

API = ("https://api.quiverlauncher.com/api/v1", "https://famous-wildebeest-660.convex.site/api/v1")
TTL = 24 * 3600
CATALOG_V = 2  # formato del catalogo salvato: dalla 0.9.x comprende port, giochi, emulatori e strumenti
RELEASE_TTL = 12 * 3600  # controllo aggiornamenti: al massimo ogni 12 ore per repository (come updates.py)
MANIFEST = ".pozzo-port.json"
UA = {"User-Agent": f"PozzoLauncher/{__version__} (+https://github.com/erpaffo/Pozzo-Launcher)"}
# id console di Quiver -> id di platforms.py (gli altri coincidono; "pc", "mobile" non hanno ROM)
CONSOLES = {"gcn": "gc", "ps1": "psx", "og xbox": "xbox", "x360": "xbox360", "gen": "megadrive", "sms": "mastersystem",
            "gg": "gamegear", "32x": "sega32x", "vb": "virtualboy", "ami": "amiga"}
# Port che compilano il gioco dentro la propria cartella: il percorso deve restare corto, altrimenti il
# compilatore di Windows non apre i file. Il limite e' la lunghezza massima della cartella del port:
# SMS Launcher costruisce "SMS-Launcher-Portable" accanto all'exe e si ferma a 92 caratteri (0.1.68).
# shortcut: limiti scritti a mano, da rivedere se il port cambia; il catalogo non li dichiara.
SHORT_PATH = {"chasem-dev/sms-launcher": 70}
log = logging.getLogger(__name__)
# all'avvio: i recomp che lo leggono (schema di RecompLauncher) non si aggiornano da soli, ci pensa Pozzo
LAUNCH_ENV = {"RECOMPLAUNCHER": "1", "RECOMPLAUNCHER_MODE": "desktop"}
KEEP_VERSIONS = 3  # versioni precedenti tenute in Ports\.backup per tornare indietro


def platform_of(console: str) -> str | None:
    pid = CONSOLES.get(console, console)
    return pid if pid in P.PLATFORMS and pid != "windows" else None


def ports_dir(cfg) -> Path:
    d = Path(cfg.app.get("ports_dir") or C.settings_path(cfg).parent / "Ports")
    d.mkdir(parents=True, exist_ok=True)
    return d


def short_dir(cfg) -> Path:
    """Cartella breve per i port che compilano sul posto: la prima scrivibile tra quelle predefinite
    (C:\\PozzoPorts spesso non si puo' creare senza permessi da amministratore)."""
    if cfg.app.get("ports_short_dir"):
        d = Path(cfg.app["ports_short_dir"])
        d.mkdir(parents=True, exist_ok=True)
        return d
    public = Path(os.environ.get("PUBLIC") or Path.home() / "Public")
    for d in [Path("C:/PozzoPorts"), *(Path(f"{x}:/PozzoPorts") for x in "DEFGH"), public / "PozzoPorts"]:
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".scrivibile"
            probe.touch()
            probe.unlink()
            return d
        except OSError:
            continue
    raise RuntimeError("Non trovo una cartella breve scrivibile per questo port: indicala nelle impostazioni dei port")


def path_problem(cfg, man: dict) -> dict | None:
    """Percorso troppo lungo per un port che compila dentro la sua cartella: {folder, length, limit, short}."""
    limit = SHORT_PATH.get((man.get("repository") or "").lower())
    if sys.platform != "win32" or not limit:
        return None
    folder = str(man.get("folder") or "")
    if not folder or len(folder) <= limit:
        return None
    try:
        short = str(short_dir(cfg) / Path(folder).name)
    except (RuntimeError, OSError):
        short = ""
    return {"folder": folder, "length": len(folder), "limit": limit, "short": short if len(short) <= limit else ""}


def _link_port(cfg, slug: str, folder: Path):
    """Ricorda un port installato fuori dalla cartella Ports (installed() guarda solo dentro Ports)."""
    links = dict(cfg.app.get("port_links") or {})
    links[slug] = str(folder)
    C.save_settings(cfg, app={"port_links": links})


TOKEN_KEYS = {"github": "github_token", "gitlab": "gitlab_token", "forgejo": "forgejo_token"}


def _token(cfg, kind: str = "github") -> str:
    from . import profilecfg as PC
    return (PC.get(cfg, TOKEN_KEYS[kind], "") or "").strip()  # token del profilo attivo


def _tokens(cfg) -> dict:
    """Token per provider (GitHub, GitLab, Codeberg/Forgejo): alzano i limiti di richieste delle API."""
    return {k: _token(cfg, k) for k in TOKEN_KEYS}


def _kind(provider: str) -> str:
    p = (provider or "github").lower()
    return "gitlab" if p == "gitlab" else "forgejo" if p == "codeberg" or p.startswith("https://") else "github"


def _get(url: str, params: dict | None = None, token: str = "", timeout: float = 20, kind: str = "github"):
    h = dict(UA)
    if token and kind == "github" and "api.github.com" in url:
        h["Authorization"] = f"Bearer {token}"
    elif token and kind == "gitlab":
        h["PRIVATE-TOKEN"] = token
    elif token and kind == "forgejo":
        h["Authorization"] = f"token {token}"
    r = httpx.get(url, params=params, headers=h, timeout=httpx.Timeout(timeout, connect=8), follow_redirects=True)
    if r.status_code == 403 and "api.github.com" in url and r.headers.get("x-ratelimit-remaining") == "0":
        raise RuntimeError("limite di GitHub raggiunto (60 richieste/ora): aggiungi un token GitHub nelle impostazioni dei port")
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------- catalogo (8.1)

def _page(base: str, cursor: str) -> dict:
    """Una pagina del catalogo, ritentata una volta: le pagine sono lente (~17 s) e un timeout isolato non deve
    buttare via le pagine gia' lette. Il cursore vuoto non si manda: dal 12/2026 l'API risponde 400."""
    params = {"os": "windows", "limit": 100, **({"cursor": cursor} if cursor else {})}
    try:
        return _get(f"{base}/apps", params, timeout=60)
    except (httpx.TimeoutException, httpx.TransportError):
        return _get(f"{base}/apps", params, timeout=60)


def _fetch_catalog(progress=None) -> list[dict]:
    """Tutte le pagine (~25 x 100 a fine 2026). progress(pagine, voci lette finora) dopo ogni pagina: la pagina
    Attivita' mostra l'avanzamento e, al primo download, la lista si riempie mentre arriva."""
    err = None
    for base in API:
        try:
            items, cursor = [], ""
            for n in range(1, 201):  # 200 pagine x 100: ampio margine sul catalogo attuale (~2.500)
                j = _page(base, cursor)
                items += j.get("items") or []
                if progress:
                    progress(n, items)
                cursor = j.get("nextCursor") or ""
                if j.get("isDone") or not cursor:
                    return items
            return items
        except (httpx.HTTPError, ValueError) as e:
            log.warning("Catalogo port da %s non letto: %s: %s", base, type(e).__name__, e)
            err = e
    raise err


_MEM: dict = {}  # copia in memoria dell'ultimo catalogo: l'apertura non rilegge e non decodifica ogni volta il database


def cached(cache) -> dict | None:
    """Ultimo catalogo salvato, anche scaduto, senza rete."""
    if not _MEM.get("cat"):
        _MEM["cat"] = cache.kv_get("ports:catalog")
        if (_MEM["cat"] or {}).get("v") != CATALOG_V:  # copia senza giochi/emulatori o senza tipo: si rilegge
            _MEM["cat"] = None
    return _MEM["cat"]


def catalog(cache, force: bool = False, progress=None) -> dict:
    """{"items", "time", "error"?, "stale"?}: se l'API non risponde resta l'ultima copia (mai una parziale)."""
    hit = cached(cache)
    if hit and not force and time.time() - hit.get("time", 0) < TTL:
        return hit
    try:
        hit = {"v": CATALOG_V, "time": time.time(),
               "items": [i for i in _fetch_catalog(progress) if "windows" in (i.get("supportedOS") or [])]}
        cache.kv_set("ports:catalog", hit)
        _MEM["cat"] = hit
        return hit
    except (httpx.HTTPError, ValueError) as e:
        msg = f"{type(e).__name__}: {e}"[:200]
        return {**hit, "stale": True, "error": msg} if hit else {"time": 0, "items": [], "error": msg}


# lista curata di recomp e port (derivata da Fulton, MIT) + cataloghi dell'utente in Ports\catalogs\*.json
CURATED = Path(__file__).resolve().parent / "data" / "ports_curated.json"
# altri port da liste pubbliche (awesome-decomp-games, retcomm-catalog): solo repository assenti da Quiver
EXTRA = CURATED.with_name("ports_extra.json")


def local_entries(cfg) -> list[dict]:
    """Voci locali nel formato di Quiver (+ "project" e "pozzo"); a parita' di slug vince il catalogo dell'utente.
    Un file rotto si salta (resta nel log)."""
    out: dict[str, dict] = {}
    files = [EXTRA, CURATED, *sorted((ports_dir(cfg) / "catalogs").glob("*.json"))]
    for f in files:
        try:
            for e in json.loads(f.read_text(encoding="utf-8")).get("items") or []:
                if isinstance(e, dict) and e.get("slug") and ((e.get("project") or {}).get("repository")):
                    out[str(e["slug"])] = {**e, "supportedOS": ["windows"], "local": True}
        except (OSError, ValueError, AttributeError) as ex:
            log.warning("Catalogo dei port %s ignorato: %s", f, ex)
    return list(out.values())


def _names(e: dict, title: bool = False) -> set[str]:
    """Nomi del progetto (non del gioco: in Quiver `name` e' il titolo, uguale per tutti i port dello stesso gioco)."""
    repo = (e.get("project") or {}).get("repository", "").split("/")[-1]
    return {normalize(x) for x in (e.get("name") if title else "", e.get("projectName"), e["slug"].replace("-", " "), repo)
            if x} - {""}


def _contained(qn: set[str], ln: set[str]) -> int:
    """Lunghezza del nome di Quiver che contiene un nome locale lungo (0 = nessuno): vince il piu' vicino."""
    return min((len(b) for a in ln if len(a) > 5 for b in qn if a in b), default=0)


def with_local(cfg, cat: dict | None) -> dict:
    """Catalogo Quiver + voci locali SENZA doppioni: una voce locale gia' in Quiver ne arricchisce la scheda
    (tipo decomp/recomp, come mettere la ROM, primo avvio, salvataggi) invece di comparire due volte."""
    cat = cat or {}
    loc = local_entries(cfg)
    stamp = (cat.get("time"), len(cat.get("items") or []), tuple((e["slug"], len(json.dumps(e))) for e in loc))
    if _MEM.get("merged_key") == stamp:
        return _MEM["merged"]
    items = [dict(e) for e in cat.get("items") or []]
    by_console: dict[str, list] = {}
    for q in items:  # nomi di Quiver calcolati una volta sola, divisi per console
        for c in q.get("consoles") or []:
            by_console.setdefault(c, []).append((q, _names(q)))
    for e in loc:
        if e.get("distinct"):  # repository gia' verificato assente da Quiver: un nome simile e' un altro progetto
            items.append(e)
            continue
        ln ={x for x in _names(e, title=True) if not x.startswith("pozzo ")}
        cands = [(q, qn) for c in e.get("consoles") or [] for q, qn in by_console.get(c, [])]
        # 1) slug di Quiver indicato dalla voce (verificato col repository); 2) nome identico; 3) nome contenuto,
        # il piu' corto (es. "Perfect Dark PC Port", non "...Dab's Mod")
        same = next((q for q in items if e.get("quiver") and q["slug"] == e["quiver"]), None) \
            or next((q for q, qn in cands if qn & ln), None)
        if not same:
            near = sorted((n, i) for i, (q, qn) in enumerate(cands) if (n := _contained(qn, ln)))
            same = cands[near[0][1]][0] if near else None
        if same:
            same["pozzo"] = {**e.get("pozzo", {}), "repository": e["project"]["repository"]}
            lq = same.setdefault("launcher", {})
            if not lq.get("setupFiles") and (e.get("launcher") or {}).get("setupFiles"):
                same["launcher"] = {**lq, "setupFiles": e["launcher"]["setupFiles"]}
        else:
            items.append(e)
    _MEM.update(merged_key=stamp, merged={**cat, "items": items})
    return _MEM["merged"]


def detail(cache, slug: str) -> dict:
    """Scheda completa (con il repository del progetto), in cache 24 ore."""
    key = "ports:app:" + slug
    hit = cache.kv_get(key, max_age=TTL)
    if hit:
        return hit
    err = None
    for base in API:
        try:
            hit = _get(f"{base}/apps/{quote(slug, safe='')}")
            cache.kv_set(key, hit)
            return hit
        except (httpx.HTTPError, ValueError) as e:
            err = e
    stale = cache.kv_get(key)
    if stale:
        return stale
    raise err


# ---------------------------------------------------------------- release e asset (8.2)

def releases(provider: str, repo: str, token: str | dict = "") -> list[dict]:
    """Release recenti (le piu' nuove prima): [{"tag", "prerelease", "url", "assets": [{"name", "url", "size"}]}].
    token: quello di GitHub, oppure {provider: token} (_tokens) per usare anche quelli di GitLab e Forgejo."""
    provider = (provider or "github").lower()
    kind = _kind(provider)
    tok = token.get(kind, "") if isinstance(token, dict) else token if kind == "github" else ""
    if provider == "gitlab":
        j = _get(f"https://gitlab.com/api/v4/projects/{quote(repo, safe='')}/releases", None, tok, kind="gitlab")
        return [{"tag": r.get("tag_name") or "", "prerelease": bool(r.get("upcoming_release")),
                 "notes": (r.get("description") or "")[:4000],
                 "url": (r.get("_links") or {}).get("self") or f"https://gitlab.com/{repo}/-/releases",
                 "assets": [{"name": a.get("name") or "", "url": a.get("direct_asset_url") or a.get("url"), "size": 0}
                            for a in (r.get("assets") or {}).get("links") or []]} for r in j]
    # provider = "codeberg", oppure la base API di un'istanza Forgejo/Gitea (https://host/api/v1)
    base = "https://codeberg.org/api/v1" if provider == "codeberg" else provider if provider.startswith("https://")         else "https://api.github.com"
    j = _get(f"{base}/repos/{repo}/releases", {"per_page": 10}, tok, kind=kind)
    return [{"tag": r.get("tag_name") or "", "prerelease": bool(r.get("prerelease")), "url": r.get("html_url") or "",
             "notes": (r.get("body") or "")[:4000],
             "assets": [{"name": a.get("name") or "", "url": a.get("browser_download_url"), "size": a.get("size") or 0,
                         "sum": (a.get("digest") or "").removeprefix("sha256:").lower()}
                        for a in r.get("assets") or []]}
            for r in j if not r.get("draft")]


def catalog_releases(cache, slug: str) -> list[dict]:
    """Release del catalogo Quiver, con il checksum SHA-256 di ogni file: sono le stesse release «verificate»
    che usa Quiver, quindi un download si puo' controllare. In cache 12 ore; [] se l'API non risponde."""
    key = "ports:crel:" + slug
    hit = cache.kv_get(key, max_age=RELEASE_TTL)
    if hit is not None:
        return hit
    for base in API:
        try:
            j = _get(f"{base}/apps/{quote(slug, safe='')}/releases")
        except (httpx.HTTPError, ValueError):
            continue
        out = []
        for r in j.get("items") or []:
            assets = [{"name": a.get("filename") or "", "url": a.get("url") or "", "size": a.get("size") or 0,
                       "sum": (a.get("checksum") or "").removeprefix("sha256:").lower()}
                      for a in r.get("assets") or [] if (a.get("os") or "") in ("windows", "any")]
            if any(a["url"] for a in assets):
                out.append({"tag": r.get("version") or "", "prerelease": bool(r.get("prerelease")), "url": "",
                            "released": r.get("releasedAt") or 0, "assets": assets})
        out.sort(key=lambda r: -r["released"])  # la piu' nuova per prima
        cache.kv_set(key, out)
        return out
    return cache.kv_get(key) or []


def pick_catalog_asset(assets: list[dict]) -> dict | None:
    """File migliore tra quelli che il catalogo dichiara per Windows: x64, poi x86, poi ARM; zip prima di 7z/exe."""
    def rank(a):
        n = a["name"].lower()
        arch = 0 if re.search(r"x64|amd64|x86[_-]64|win64", n) else \
            1 if re.search(r"x86(?!_64)|win32", n) else 3 if "arm" in n else 2
        ext = next((i for i, e in enumerate((".zip", ".7z", ".rar", ".exe", ".msi")) if n.endswith(e)), 5)
        return arch, ext
    return min(assets, key=rank) if assets else None


def same_tag(a: str, b: str) -> bool:
    """«V1» e «v1.0» sono tag diversi; «V1» e «v1» sono la stessa release."""
    return bool(a) and bool(b) and a.strip().lstrip("vV").lower() == b.strip().lstrip("vV").lower()


def verified_asset(cache, slug: str, tag: str, name_filter: str = "") -> dict | None:
    """Il file della stessa release nel catalogo Quiver (con checksum SHA-256), se c'e'."""
    for r in catalog_releases(cache, slug):
        if same_tag(r["tag"], tag):
            return pick_catalog_asset([a for a in r["assets"] if name_filter.lower() in a["name"].lower()])
    return None


# regole come PlatformAssetMatcher di Quiver: scarta iOS/console dedicate, simboli di debug, file accessori
# e ogni segno di un altro sistema; tiene i segni espliciti di Windows e gli archivi senza etichetta
_NON_WIN = ("linux", "macos", "osx", "darwin", "apple", ".deb", ".rpm", "appimage", "flatpak", ".dmg", ".pkg",
            "android", "arm64-v8a", ".apk", "switch")
_WIN = ("windows", "win64", "win32", "win-x64", "win-x86", "-win.", "_win.", ".exe", ".msi", "msvc", "mingw")
_DEVICE = re.compile(r"(?:^|[^a-z0-9])(?:ios|ipados|iphone|ipad|iphoneos|xbox(?:360)?|portmaster|stockos\d*|rg\d{2,3}[a-z0-9]*|"
                     r"3ds|nds|gba|gbc|gcn|wiiu|wii|switch|psp|vita|ps[1-5]|n64|snes|saturn|dreamcast)"
                     r"(?:$|[^a-z0-9])|\.ipa(?:$|[._-])")
_DEBUG = re.compile(r"(?:^|[._-])(?:pdb|pdbs|symbols|debugsymbols|debug[._-]symbols)(?:$|[._-])")
# archivi del codice sorgente o del solo server dedicato: non sono il gioco per Windows
_SOURCE = re.compile(r"(?:^|[._-])(?:source|sources|src|srcdist|sourcecode)(?:$|[._-])|(?:^|[._-])dedicated(?:$|[._-])")
# pacchetti che non sono il gioco: SDK, editor, documentazione, asset, ridistribuibili
_EXTRA_PACK = re.compile(r"(?:^|[._-])(?:sdk|devkit|docs?|wiki|assets|template|convert[-_]kit|vc[_]?redist|redist)"
                         r"(?:$|[._-])")
_AUX = (".sha256", ".sha1", ".md5", ".sig", ".asc", ".txt", ".json", ".md", ".yml", ".blockmap")
_ARCHIVES = (".zip", ".7z", ".rar")


def is_windows_asset(name: str) -> bool:
    n = (name or "").lower()
    if not n or _DEVICE.search(n) or _DEBUG.search(n) or _SOURCE.search(n) or _EXTRA_PACK.search(n) \
            or n.endswith(_AUX) or any(m in n for m in _NON_WIN) or re.search(r"(?:^|[^a-z0-9])mac(?:$|[^a-z0-9])", n):
        return False
    return any(m in n for m in _WIN) or bool(re.search(r"[_-]win[_-]|[_-]win\d|^win[_-]", n)) or n.endswith(_ARCHIVES)


def pick_asset(assets: list[dict], name_filter: str = "") -> dict | None:
    """Asset Windows migliore: prima x64 (poi x86, poi ARM), prima zip (poi 7z/rar, poi installer)."""
    c = [a for a in assets if is_windows_asset(a["name"]) and name_filter.lower() in a["name"].lower()]

    def rank(a):
        n = a["name"].lower()
        arch = 2 if re.search(r"arm64|aarch64", n) else 1 if re.search(r"x86(?!_64)|i[3-6]86|win32", n) else 0
        ext = next((i for i, e in enumerate((".zip", ".7z", ".rar", ".exe", ".msi")) if n.endswith(e)), 5)
        return arch, ext
    return min(c, key=rank) if c else None


def pick_release(rels: list[dict], name_filter: str = "") -> tuple[dict, dict] | None:
    """Ultima release stabile con un asset Windows (altrimenti la piu' nuova che ne ha uno)."""
    for stable in (True, False):
        for r in rels:
            if stable and r["prerelease"]:
                continue
            a = pick_asset(r["assets"], name_filter)
            if a:
                return r, a
    return None


# ---------------------------------------------------------------- download ed estrazione

def _download(url: str, dest: Path, progress=None, token: str = ""):
    h = dict(UA)
    if token and "github.com" in url:
        h["Authorization"] = f"Bearer {token}"
    with httpx.stream("GET", url, headers=h, timeout=httpx.Timeout(60, connect=10), follow_redirects=True) as r:
        r.raise_for_status()
        total, done = int(r.headers.get("content-length") or 0), 0
        with open(dest, "wb") as f:
            for b in r.iter_bytes(1 << 20):
                f.write(b)
                done += len(b)
                if progress:
                    progress(done, total)


def _extract(archive: Path, out: Path, name: str):
    n = name.lower()
    if n.endswith((".zip", ".7z", ".rar")):
        # stesso estrattore dei download: percorsi fuori cartella e collegamenti scartati, tetto anti zip-bomb.
        # Porta gia' su di un livello la cartella unica dell'archivio
        from .downloads import extract as X  # import qui: serve solo a chi installa
        work = out.with_name(out.name + ".estrazione")
        shutil.rmtree(work, ignore_errors=True)
        try:
            got = X.extract(archive, work)[0]
            got.rename(out)  # come mkdir: errore se `out` c'e' gia'
        except X.ArchiveError as e:
            raise RuntimeError(f"estrazione di {name} non riuscita: {e}") from e
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return
    out.mkdir(parents=True)
    if re.search(r"\.tar(\.\w+)?$|\.tgz$", n):
        with tarfile.open(archive) as t:
            t.extractall(out, filter="data")
    else:  # .exe portatile o installer: si copia cosi' com'e'
        shutil.copy2(archive, out / name)
    # archivio con una sola cartella dentro: il contenuto sale di un livello
    kids = list(out.iterdir())
    if len(kids) == 1 and kids[0].is_dir():
        inner = kids[0]
        for k in list(inner.iterdir()):
            k.rename(out / k.name)
        inner.rmdir()


def release_files(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def _work(cfg, name: str) -> Path:
    d = ports_dir(cfg) / ".tmp" / name
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    return d


def _stage(cfg, asset: dict, folder_name: str, files_to_add: list[str], progress=None) -> tuple[Path, list[str]]:
    """Scarica ed estrae l'asset in una cartella temporanea; ritorna (cartella, file della release).
    Se la release dichiara il checksum SHA-256, un file diverso viene rifiutato."""
    work = _work(cfg, folder_name)
    arc = work / ("download" + "".join(Path(asset["name"]).suffixes[-2:]))
    try:
        _download(asset["url"], arc, progress, _token(cfg))
        want = (asset.get("sum") or "").lower()
        if want and _sha256(arc) != want:
            raise RuntimeError("il file scaricato non corrisponde al checksum della release: download rifiutato")
        staged = work / "files"
        _extract(arc, staged, asset["name"])
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise
    arc.unlink()
    for f in files_to_add or []:  # es. portable.txt: il port salva i dati nella sua cartella
        p = _inside(staged, f)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()
    return staged, release_files(staged)


# ---------------------------------------------------------------- port installati

def read_manifest(folder: Path) -> dict | None:
    try:
        return json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_manifest(folder: Path, man: dict):
    tmp = folder / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, folder / MANIFEST)


def installed(cfg) -> dict[str, dict]:
    """{slug: manifesto} dei port nella cartella Ports (le cartelle con il punto sono di servizio)."""
    out = {}
    for d in sorted(ports_dir(cfg).iterdir()):
        if d.is_dir() and not d.name.startswith("."):
            m = read_manifest(d)
            if m and m.get("slug"):
                out[m["slug"]] = {**m, "folder": str(d)}
    return out


_SKIP_EXE = re.compile(r"unins|uninstall|crash|redist|vcredist|vc_redist|dxsetup|directx|dotnet|prereq|updater|"
                       r"elevate|helper|reporter", re.I)


def exe_candidates(folder: Path, preferred: list[str] | None = None) -> list[str]:
    """Eseguibili avviabili (relativi alla cartella): prima quelli indicati dal catalogo, poi i meno profondi."""
    pats = [p.lower() for p in preferred or []]
    exes = [p for p in folder.rglob("*.exe") if p.is_file() and not p.is_symlink()]
    exes = [p for p in exes if any(fnmatch.fnmatch(p.name.lower(), x) for x in pats) or not _SKIP_EXE.search(p.name)]
    exes.sort(key=lambda p: (not any(fnmatch.fnmatch(p.name.lower(), x) for x in pats),
                             len(p.relative_to(folder).parts), -p.stat().st_size))
    return [p.relative_to(folder).as_posix() for p in exes]


def user_files(folder: Path, man: dict) -> list[Path]:
    """File dell'utente (salvataggi, configurazione, mod): tutto cio' che non viene dalla release."""
    rel = set(man.get("files") or [])
    if not rel:  # cartella aggiunta a mano: non si sa cosa sia della release
        return []
    return [p for p in folder.rglob("*") if p.is_file() and p.name != MANIFEST
            and p.relative_to(folder).as_posix() not in rel]


def install(cfg, cache, slug: str, progress=None, say=print, tag: str = "") -> dict:
    """Installa (o aggiorna, se c'e' gia') un port del catalogo all'ultima release Windows,
    oppure alla release `tag` scelta dall'utente: quella resta bloccata (niente aggiornamenti) finche' non si sblocca."""
    merged = next((x for x in with_local(cfg, cached(cache)).get("items") or [] if x["slug"] == slug), {})
    d = {"entry": merged, "project": merged["project"]} if merged.get("local") else detail(cache, slug)
    e, proj = d.get("entry") or {}, d.get("project") or {}
    extra = merged.get("pozzo") or {}  # dalla lista curata: tipo, come mettere la ROM, primo avvio, salvataggi
    if not proj.get("repository"):
        raise RuntimeError("il catalogo non indica il repository di questo port")
    launcher = e.get("launcher") or {}
    say(f"Cerco l'ultima release di {proj['repository']}…")
    flt = launcher.get("releaseAssetFilter") or ""
    rels = releases(proj.get("provider"), proj["repository"], _tokens(cfg))
    got = pick_release([r for r in rels if r["tag"] == tag] if tag else rels, flt)
    if not got:
        raise RuntimeError("nessun file per Windows nelle release del progetto")
    rel, asset = got
    # stessa release nel catalogo Quiver: si scarica il suo file «verificato» (checksum SHA-256)
    asset = verified_asset(cache, slug, rel["tag"], flt) or asset
    man = {"slug": slug, "name": e.get("name") or slug, "consoles": e.get("consoles") or [],
           "type": e.get("projectType") or "port",
           "games": [g.get("title") for g in e.get("games") or [] if g.get("title")],
           "provider": proj.get("provider") or "github", "repository": proj["repository"],
           "art": e.get("libraryArt") or {}, "description": e.get("description") or "",
           "developer": (e.get("developer") or {}).get("name") or "",
           "preferred": (launcher.get("preferredExecutables") or {}).get("windows") or [],
           "files_to_add": launcher.get("filesToAdd") or [], "asset_filter": launcher.get("releaseAssetFilter") or "",
           "mods": launcher.get("mods") or {}, "pin": tag or None,
           # versione del catalogo all'installazione: finche' resta uguale non si chiede a GitHub (vedi latest)
           "catalog_version": merged.get("lastReleaseVersion") or e.get("lastReleaseVersion") or "",
           **{k: extra[k] for k in ("kind", "setup", "first_run", "saves", "reveal") if extra.get(k)}}
    return deploy(cfg, launcher.get("folderName") or slug, man, rel, asset, progress, say)


def _target(cfg, folder_name: str, slug: str, repository: str = "") -> Path:
    """Cartella del port: quella gia' scelta (anche fuori da Ports) o una breve, se il percorso predefinito
    supera il limite dei port che compilano dentro la propria cartella."""
    linked = (cfg.app.get("port_links") or {}).get(slug)
    if linked:
        return Path(linked)
    folder = _inside(ports_dir(cfg), folder_name)
    limit = SHORT_PATH.get((repository or "").lower())
    if not limit or sys.platform != "win32" or len(str(folder)) <= limit:
        return folder
    short = short_dir(cfg) / folder.name
    if len(str(short)) > limit:
        raise RuntimeError(f"Il percorso e' troppo lungo per questo port (al massimo {limit} caratteri): "
                           f"scegli una cartella dei port piu' corta nelle impostazioni")
    return short


def _running(folder: Path) -> bool:
    """Un processo sta usando la cartella del port (il launcher o il gioco)."""
    try:
        import psutil
    except ImportError:
        return False
    root = os.path.normcase(str(folder.resolve())) + os.sep
    for p in psutil.process_iter(["exe"]):
        exe = p.info.get("exe") or ""
        if exe and os.path.normcase(exe).startswith(root):
            return True
    return False


def move_short(cfg, slug: str, say=print) -> dict:
    """Sposta un port gia' installato in una cartella breve, con i file dell'utente (salvataggi, configurazione);
    la cartella di prima resta in Ports\\.backup come copia di sicurezza."""
    man = all_installed(cfg).get(slug)
    if not man:
        raise KeyError(slug)
    folder = Path(man["folder"])
    if folder.parent.resolve() != ports_dir(cfg).resolve():
        raise RuntimeError("Il port e' gia' fuori dalla cartella dei port: spostalo a mano")
    if _running(folder):
        raise RuntimeError("Chiudi il gioco e il suo launcher prima di spostare il port")
    dst = short_dir(cfg) / folder.name
    if dst.exists():
        raise RuntimeError(f"La cartella {dst} esiste gia': liberala o cambia la cartella breve nelle impostazioni dei port")
    limit = SHORT_PATH.get((man.get("repository") or "").lower())
    if limit and len(str(dst)) > limit:
        raise RuntimeError(f"Il percorso {dst} e' ancora troppo lungo ({len(str(dst))} caratteri, il massimo per "
                           f"questo port e' {limit}): scegli una cartella breve piu' corta nelle impostazioni")
    say(f"Questo port non sta in un percorso cosi' lungo: lo sposto in {dst}")
    shutil.copytree(folder, dst, symlinks=True)
    bak = ports_dir(cfg) / ".backup" / (folder.name + "-percorso-lungo")
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(bak, ignore_errors=True)
    try:
        folder.rename(bak)
    except OSError:
        shutil.rmtree(dst, ignore_errors=True)
        raise RuntimeError("la cartella del port e' in uso: chiudi il gioco e riprova")
    _link_port(cfg, slug, dst)
    write_manifest(dst, {**{k: v for k, v in man.items() if k != "folder"}, "short_path": True})
    say(f"Port in {dst}; la cartella di prima e' in {bak}")
    return {**man, "folder": str(dst)}


def deploy(cfg, folder_name: str, man: dict, rel: dict, asset: dict, progress=None, say=print) -> dict:
    """Mette la release nella cartella del port. Se il port c'e' gia': copia di sicurezza della cartella
    (Ports\\.backup\\<cartella>@<versione>, le ultime KEEP_VERSIONS: si puo' tornare indietro con rollback())
    e i file dell'utente passano alla versione nuova."""
    folder = _target(cfg, folder_name, man.get("slug") or "", man.get("repository") or "")
    say(f"Scarico {asset['name']}…")
    staged, files = _stage(cfg, asset, folder.name, man.get("files_to_add"), progress)
    old = read_manifest(folder) if folder.exists() else None
    if folder.exists():
        try:
            bak = _swap(cfg, folder, staged, old)
        except RuntimeError:
            shutil.rmtree(staged.parent, ignore_errors=True)
            raise
        kept = _carry_user_files(bak, folder, (old or {}).get("files") or [], files)
        say(f"Copia di sicurezza in {bak}; {kept} file tuoi (salvataggi, configurazione, mod) conservati")
    else:
        folder.parent.mkdir(parents=True, exist_ok=True)
        staged.rename(folder)
    shutil.rmtree(staged.parent, ignore_errors=True)
    cands = exe_candidates(folder, man.get("preferred"))
    exe = (old or {}).get("exe")
    man = {**(old or {}), **man, "version": rel["tag"], "release_url": rel["url"], "asset": asset["name"],
           "files": files, "installed_at": time.time(), "sha256": (asset.get("sum") or "").lower(),
           "short_path": folder.parent.resolve() != ports_dir(cfg).resolve() or bool((old or {}).get("short_path")),
           "exe": exe if exe in cands else (cands[0] if cands else ""), "skip": None, "pin": man.get("pin")}
    write_manifest(folder, man)
    if folder.parent.resolve() != ports_dir(cfg).resolve():
        # cartella breve per un port che compila sul posto: la libreria la trova da qui
        _link_port(cfg, man["slug"], folder)
        say(f"Cartella del port fuori da Ports, in un percorso breve: {folder}")
    say(f"Installato {man['name']} {rel['tag']}")
    return {**man, "folder": str(folder), "candidates": cands}


def _backup_dir(cfg, folder: Path, version: str) -> Path:
    return ports_dir(cfg) / ".backup" / f"{folder.name}@{re.sub(r'[^\w.-]+', '_', version or 'senza-versione')}"


def _backups(cfg, name: str) -> list[Path]:
    """Copie tenute del port, le piu' recenti prima: <cartella>@<versione> e quella senza versione delle 0.21.x."""
    root = ports_dir(cfg) / ".backup"
    found = [*root.glob(f"{glob_escape(name)}@*"), *([root / name] if (root / name).is_dir() else [])]
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def _swap(cfg, folder: Path, new: Path, old: dict | None) -> Path:
    """La cartella attuale va in .backup (per versione), `new` prende il suo posto; tiene le ultime KEEP_VERSIONS."""
    bak = _backup_dir(cfg, folder, (old or {}).get("version") or "")
    shutil.rmtree(bak, ignore_errors=True)
    bak.parent.mkdir(parents=True, exist_ok=True)
    try:
        folder.rename(bak)
    except OSError:
        raise RuntimeError("la cartella del port e' in uso: chiudi il gioco e riprova")
    new.rename(folder)
    for extra in _backups(cfg, folder.name)[KEEP_VERSIONS:]:
        shutil.rmtree(extra, ignore_errors=True)
    return bak


def _carry_user_files(src: Path, dst: Path, src_release: list[str], dst_release: list[str]) -> int:
    """Copia in `dst` i file dell'utente di `src` (quelli che non vengono dalla release): salvataggi, config, mod."""
    old_rel, kept = set(src_release), 0
    for f in src.rglob("*"):
        r = f.relative_to(src).as_posix()
        if not f.is_file() or f.name == MANIFEST or r in old_rel or (not old_rel and r in dst_release):
            continue  # file della vecchia release (o, senza elenco, gia' presente nella nuova)
        out = dst / r
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, out)
        kept += 1
    return kept


def versions_kept(cfg, slug: str) -> list[str]:
    """Versioni precedenti a cui si puo' tornare (le piu' recenti prima)."""
    m = all_installed(cfg).get(slug)
    if not m:
        raise KeyError(slug)
    out = []
    for b in _backups(cfg, Path(m["folder"]).name):
        v = (read_manifest(b) or {}).get("version")
        if v and v not in out and v != m.get("version"):
            out.append(v)
    return out


def rollback(cfg, slug: str, version: str, say=print) -> dict:
    """Torna a una versione tenuta in .backup: i file dell'utente di adesso la seguono, la versione bloccata e'
    quella ripristinata (l'aggiornamento automatico non la sostituisce subito)."""
    m = all_installed(cfg).get(slug)
    if not m:
        raise KeyError(slug)
    folder = Path(m["folder"])
    src = next((b for b in _backups(cfg, folder.name) if (read_manifest(b) or {}).get("version") == version), None)
    if not src:
        raise RuntimeError(f"La versione {version} non e' piu' tra le copie tenute")
    if _running(folder):
        raise RuntimeError("Chiudi il gioco prima di cambiare versione")
    restored = read_manifest(src) or {}
    tmp = src.with_name(src.name + ".ripristino")
    shutil.rmtree(tmp, ignore_errors=True)
    src.rename(tmp)
    try:
        bak = _swap(cfg, folder, tmp, {k: v for k, v in m.items() if k != "folder"})
    except RuntimeError:
        tmp.rename(src)  # la copia resta disponibile
        raise
    kept = _carry_user_files(bak, folder, m.get("files") or [], restored.get("files") or [])
    man = {**restored, **{k: m[k] for k in ("exe", "window", "installed_mods", "auto") if k in m}, "pin": version}
    write_manifest(folder, man)
    say(f"Tornato a {m.get('name') or slug} {version}; {kept} file tuoi conservati")
    return {**man, "folder": str(folder)}


def project_url(m: dict) -> str:
    """Pagina del progetto secondo il provider (non solo GitHub)."""
    repo, prov = m.get("repository") or "", (m.get("provider") or "github").lower()
    if not repo:
        return ""
    if prov.startswith("https://"):  # istanza Forgejo/Gitea: https://host/api/v1
        return prov.split("/api/", 1)[0] + "/" + repo
    return {"gitlab": "https://gitlab.com/", "codeberg": "https://codeberg.org/"}.get(prov, "https://github.com/") + repo


def add_folder(cfg, path: str, name: str = "", consoles: list[str] | None = None, repo: str = "") -> dict:
    """Port aggiunto a mano (8.7): una cartella gia' scaricata, facoltativamente legata a un repository."""
    folder = Path(path)
    if not folder.is_dir():
        raise ValueError("cartella non trovata")
    cands = exe_candidates(folder)
    if not cands:
        raise ValueError("nessun .exe nella cartella")
    slug = "manual-" + re.sub(r"[^a-z0-9]+", "-", (name or folder.name).lower()).strip("-")
    man = {**(read_manifest(folder) or {}), "slug": slug, "name": name or folder.name, "consoles": consoles or [],
           "games": [name or folder.name], "provider": "github", "repository": repo, "manual": True,
           "exe": cands[0], "installed_at": time.time()}
    if folder.parent.resolve() != ports_dir(cfg).resolve():
        _link_port(cfg, slug, folder)  # fuori dalla cartella Ports: si ricorda dove sta
    write_manifest(folder, man)
    return {**man, "folder": str(folder), "candidates": cands}


def split_repo(repo: str, provider: str = "github") -> tuple[str, str]:
    """'utente/progetto', 'gitlab:utente/progetto' o un indirizzo completo -> (provider, utente/progetto)."""
    r = (repo or "").strip()
    m = re.match(r"https?://(gitlab\.com|github\.com|codeberg\.org)/(.+?)(?:\.git)?/?$", r)
    other = re.match(r"https://([\w.-]+\.[a-z]{2,})/([\w.-]+/[\w.-]+?)(?:\.git)?/?$", r)
    if m:
        provider, r = {"gitlab.com": "gitlab", "github.com": "github", "codeberg.org": "codeberg"}[m.group(1)], m.group(2)
    elif other:  # istanza Forgejo/Gitea (releases() usa la sua API v1)
        provider, r = f"https://{other.group(1)}/api/v1", other.group(2)
    else:
        m = re.match(r"(github|gitlab|codeberg)\s*:\s*(.+)", r, re.I)
        if m:
            provider, r = m.group(1).lower(), m.group(2)
    r = r.strip("/")
    r = r[:-4] if r.endswith(".git") else r
    if not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)+", r):
        raise ValueError("scrivi il repository come utente/progetto (anche gitlab:utente/progetto)")
    return provider, r


def add_repo(cfg, repo: str, name: str = "", consoles: list[str] | None = None, progress=None, say=print,
             provider: str = "github") -> dict:
    """Port o app aggiunti a mano da un repository qualsiasi (GitHub, GitLab, Codeberg)."""
    provider, repo = split_repo(repo, provider)
    got = pick_release(releases(provider, repo, _tokens(cfg)))
    if not got:
        raise RuntimeError("nessun file per Windows nelle release del progetto")
    name = name or repo.split("/")[-1]
    man = {"slug": "manual-" + re.sub(r"[^a-z0-9]+", "-", repo.lower()).strip("-"), "name": name,
           "consoles": consoles or [], "games": [name], "provider": provider, "repository": repo, "manual": True}
    return deploy(cfg, re.sub(r"[^\w.-]+", "-", repo.replace("/", "-")), man, *got, progress=progress, say=say)


def all_installed(cfg) -> dict[str, dict]:
    """Port nella cartella Ports + quelli aggiunti a mano da altre cartelle."""
    out = installed(cfg)
    for slug, path in (cfg.app.get("port_links") or {}).items():
        m = read_manifest(Path(path))
        if m and slug not in out:
            out[slug] = {**m, "folder": path}
    return out


WINDOW_MODES = ("windowed", "borderless", "fullscreen")


def window_mode(cfg, slug: str, body: dict) -> str | None:
    """Modalita' della finestra per l'avvio: quella scelta adesso (salvata nel manifesto con «remember»),
    altrimenti quella salvata; None = va chiesta all'utente."""
    mode = body.get("window")
    if mode in WINDOW_MODES:
        if body.get("remember"):
            set_manifest(cfg, slug, window=mode)
        return mode
    m = all_installed(cfg).get(slug) or {}
    return m.get("window") if m.get("window") in WINDOW_MODES else None


def set_manifest(cfg, slug: str, **values) -> dict:
    m = all_installed(cfg).get(slug)
    if not m:
        raise KeyError(slug)
    folder = Path(m.pop("folder"))
    m.update(values)
    write_manifest(folder, m)
    return {**m, "folder": str(folder)}


def uninstall(cfg, slug: str):
    """Sposta la cartella del port nel Cestino (cancellazione definitiva solo fuori da Windows)."""
    m = all_installed(cfg).get(slug)
    if not m:
        raise KeyError(slug)
    folder = Path(m["folder"])
    links = dict(cfg.app.get("port_links") or {})
    if slug in links:  # fuori dalla cartella Ports
        links.pop(slug)
        C.save_settings(cfg, app={"port_links": links or None})
        if not m.get("short_path"):  # aggiunto a mano da un'altra cartella: il disco resta com'e'
            (folder / MANIFEST).unlink(missing_ok=True)
            return
    else:
        _inside(ports_dir(cfg), folder.name)
    if sys.platform == "win32":
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::"
                            "DeleteDirectory($env:GS_PORT_DIR, 'OnlyErrorDialogs', 'SendToRecycleBin')"],
                           env={**os.environ, "GS_PORT_DIR": str(folder)}, capture_output=True, timeout=120,
                           creationflags=0x08000000)
        if r.returncode or folder.exists():
            raise RuntimeError("non riesco a spostare la cartella nel Cestino (il gioco e' aperto?)")
    else:
        shutil.rmtree(folder)


# ---------------------------------------------------------------- aggiornamenti (8.5)

def _catalog_version(cache, slug: str) -> str:
    """Versione che il catalogo indica per il port (lastReleaseVersion), dalla copia salvata; "" se non c'e'."""
    cat = cached(cache) or {}
    if _MEM.get("ver_key") != cat.get("time"):
        _MEM.update(ver_key=cat.get("time"), vers={i["slug"]: i.get("lastReleaseVersion") or "" for i in cat.get("items") or []})
    return _MEM["vers"].get(slug, "")


def latest(cache, man: dict, token: str | dict = "", force: bool = False, offline: bool = False) -> dict | None:
    """Ultima release Windows del port: {"tag", "url"}; in cache 12 ore per repository.
    Risparmio di richieste: se la versione del catalogo e' ancora quella che c'era all'installazione, nulla e' uscito
    e GitHub non si interroga. Il catalogo non decide MAI che c'e' un aggiornamento (i suoi nomi di versione non sempre
    sono i tag di GitHub): se cambia, la versione vera si legge dalle release."""
    if not man.get("repository"):
        return None
    key = f"ports:rel:{man.get('provider')}:{man['repository']}:{man.get('asset_filter') or ''}"
    hit = cache.kv_get(key)
    cv = _catalog_version(cache, man.get("slug") or "")
    known_newer = (hit or {}).get("tag") not in (None, "", man.get("version"))  # un aggiornamento gia' visto resta
    if not force and cv and cv == man.get("catalog_version") and not known_newer:
        return {"time": time.time(), "tag": man.get("version") or "", "url": man.get("release_url") or "", "notes": ""}
    if offline or (hit and not force and time.time() - hit.get("time", 0) < RELEASE_TTL):
        return hit
    try:
        got = pick_release(releases(man.get("provider"), man["repository"], token), man.get("asset_filter") or "")
    except (httpx.HTTPError, ValueError, RuntimeError):
        return hit
    hit = {"time": time.time(), "tag": got[0]["tag"] if got else "", "url": got[0]["url"] if got else "",
           "notes": got[0].get("notes") or "" if got else ""}
    cache.kv_set(key, hit)
    return hit


def update_info(cache, man: dict, token: str = "", force: bool = False, offline: bool = False) -> dict:
    lt = latest(cache, man, token, force, offline) or {}
    tag = lt.get("tag") or ""
    newer = bool(tag) and tag != man.get("version") and tag != man.get("skip") and not man.get("pin")
    return {"latest": tag, "latest_url": lt.get("url") or "", "update": newer, "notes": lt.get("notes") or "",
            "pin": man.get("pin") or "", "auto": man.get("auto")}


def update_all(cfg, cache, token: str = "", say=print, default: bool = True) -> list[str]:
    """Aggiorna da sola le voci installate con una versione nuova (quelle saltate o bloccate restano ferme).
    E' il «patch in casa»: la patch la installa il launcher, senza aprire quello del gioco.
    Ogni port puo' scegliere da se' (manifesto "auto"); None = `default`, l'impostazione generale."""
    done = []
    for slug, m in all_installed(cfg).items():
        if not (default if m.get("auto") is None else m["auto"]):
            continue
        if not update_info(cache, m, token)["update"]:  # cache di 12 ore: nessuna raffica di richieste
            continue
        try:
            if m.get("manual"):
                add_repo(cfg, m["repository"], m.get("name", ""), m.get("consoles"), say=say,
                         provider=m.get("provider") or "github")
            else:
                install(cfg, cache, slug, say=say)
            done.append(slug)
        except Exception as e:  # una voce che non si aggiorna (cartella in uso, rete) non ferma le altre
            say(f"{slug}: aggiornamento non riuscito ({type(e).__name__}: {e})")
    return done


# ---------------------------------------------------------------- ROM della libreria (8.4, 8.6)

def rom_index(games: list[dict], online: bool = False) -> dict[tuple[str, str], list[dict]]:
    """(console, titolo normalizzato) -> giochi ROM della libreria (stessa corrispondenza di «Giochi gratis»).
    online=True: i giochi degli store online di quella console, da cui la ROM si puo' scaricare."""
    idx: dict = {}
    for g in games:
        if (g.get("store") == "online") if online else (not g.get("store") and g.get("files")):
            idx.setdefault((g["platform"], normalize(g["title"])), []).append(g)
    return idx


def roms_for(entry: dict, idx: dict) -> list[dict]:
    titles = {normalize(t) for t in [*(g.get("title") for g in entry.get("games") or [] if isinstance(g, dict)),
                                      *(entry.get("games") or [] if entry.get("manual") else []), entry.get("name")]
              if isinstance(t, str) and t}
    out = []
    for c in entry.get("consoles") or []:
        pid = platform_of(c)
        for t in titles:
            out += [g for g in idx.get((pid, t), []) if g not in out]
    return out


# primi 4 byte di una ROM N64 nei tre ordini dei dump: z64 (big endian, quello che vogliono i recomp), v64, n64
N64_MAGIC = {b"\x80\x37\x12\x40": "z64", b"\x37\x80\x40\x12": "v64", b"\x40\x12\x37\x80": "n64"}
N64_MAX = 128 << 20  # le cartucce N64 arrivano a 64 MB: oltre non e' una ROM N64


def n64_normalize(data: bytes) -> bytes:
    """ROM N64 in ordine z64 (una .v64/.n64 diventa uguale byte per byte al dump .z64, quindi ha lo stesso hash)."""
    from array import array
    kind = N64_MAGIC.get(bytes(data[:4]))
    if kind in (None, "z64") or len(data) % 4:
        return bytes(data)
    a = array("H" if kind == "v64" else "I", data)
    a.byteswap()  # v64: coppie di byte scambiate; n64: parole di 4 byte rovesciate
    return a.tobytes()


def n64_info(data: bytes) -> dict:
    """Nome interno (0x20) e ID della cartuccia (0x3B: es. NZSE = Majora's Mask USA) di una ROM N64 qualsiasi."""
    z = n64_normalize(data[:0x40])
    if bytes(z[:4]) != b"\x80\x37\x12\x40":
        return {}
    return {"name": z[0x20:0x34].decode("ascii", "replace").strip(" \x00"), "id": z[0x3B:0x3F].decode("ascii", "replace")}


def _read_rom(f) -> bytes | None:
    """Contenuto normalizzato se e' una ROM N64 in ordine diverso da z64, altrimenti None (si legge a pezzi)."""
    head = f.read(4)
    f.seek(0)  # file e membri degli zip si possono riavvolgere
    if N64_MAGIC.get(head) not in ("v64", "n64"):
        return None
    return n64_normalize(f.read(N64_MAX))


def _hashes(f, algos: set[str]) -> dict[str, str]:
    """Tutti gli hash richiesti in un solo passaggio (sha1, md5, sha256..., crc32); ROM N64 v64/n64 prima normalizzate."""
    hs = {a: hashlib.new(a) for a in algos if a != "crc32"}
    crc = 0
    data = _read_rom(f)
    chunks = [data] if data is not None else iter(lambda: f.read(1 << 20), b"")
    for b in chunks:
        for h in hs.values():
            h.update(b)
        crc = zlib.crc32(b, crc)
    out = {a: h.hexdigest().lower() for a, h in hs.items()}
    if "crc32" in algos:
        out["crc32"] = f"{crc & 0xFFFFFFFF:08x}"
    return out


def _hash(f, algo: str) -> str:
    return _hashes(f, {algo})[algo]


def find_rom(sf: dict, paths: list[Path]) -> tuple[Path, str] | None:
    """(file, membro dello zip o "") della ROM con uno degli hash accettati dal port."""
    want = {(a.get("algo") or "sha1").lower(): set() for a in sf.get("accepted") or []}
    for a in sf.get("accepted") or []:
        want[(a.get("algo") or "sha1").lower()].add((a.get("value") or "").lower())
    exts = {e.lower().lstrip(".") for e in sf.get("extensions") or []}
    # una ROM N64 .v64/.n64 vale come la .z64 richiesta: gli hash si calcolano sui byte normalizzati
    exts |= {"z64", "v64", "n64"} if exts & {"z64", "v64", "n64"} else set()
    heads = {h.upper() for h in sf.get("headers") or []}
    if not want and heads:  # lista curata senza hash: basta il nome scritto nella ROM N64 (come Fulton)
        def ok_head(f):
            return (n64_info(f.read(0x40)).get("name") or "").upper() in heads
        return _scan(paths, exts, ok_head)
    return _scan(paths, exts, lambda f: any(h.get(a) in vals for h in [_hashes(f, set(want))] for a, vals in want.items()))


def _scan(paths: list[Path], exts: set[str], test) -> tuple[Path, str] | None:
    """Primo file (o membro di uno zip con estensione ammessa) per cui test(file aperto) e' vero."""
    for p in paths:
        try:
            if p.suffix.lower() == ".zip":
                with zipfile.ZipFile(p) as z:
                    for m in z.infolist():
                        if not m.is_dir() and (not exts or m.filename.rsplit(".", 1)[-1].lower() in exts):
                            with z.open(m) as f:
                                if test(f):
                                    return p, m.filename
            elif p.is_file():  # file singolo: lo ha scelto l'utente o e' la ROM della libreria, si prova comunque
                with open(p, "rb") as f:
                    if test(f):
                        return p, ""
        except (OSError, zipfile.BadZipFile, ValueError):
            continue
    return None


def setup_rom(folder: Path, sf: dict, src: Path, member: str = "") -> Path:
    """Copia la ROM giusta dove il port la vuole (destinazione del catalogo, dentro la cartella del port).
    Una ROM N64 .v64/.n64 si scrive in ordine z64 (quello degli hash accettati); l'originale non si tocca."""
    dst = _inside(folder, sf["destination"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src) if member else contextlib.nullcontext() as z,             (z.open(member) if member else open(src, "rb")) as f:
        data = _read_rom(f)
        if data is not None:
            dst.write_bytes(data)
        else:
            with open(dst, "wb") as out:
                shutil.copyfileobj(f, out, 1 << 20)
    return dst


# ---------------------------------------------------------------- mod (8.9)

MOD_MAX_DOWNLOAD, MOD_HOSTS, _host_ok = M.MOD_MAX_DOWNLOAD, M.MOD_HOSTS, M.host_ok
parse_thunderstore, parse_mod_page = M.parse_thunderstore, M.parse_mod_page
_mod_download, _extract_mod_zip = M.download, M.extract_files


def _plat(c: str) -> str:
    return platform_of(c) or c


def mod_matches(item: dict, games: list[str], consoles: list[str]) -> bool:
    return M.mod_matches(item, games, consoles, _plat)


def mod_list(cache, mods: dict, games: list[str] = (), consoles: list[str] = ()) -> list[dict]:
    return M.mod_list(cache, mods, games, consoles, _plat)


def _bps_num(p: bytes, i: int) -> tuple[int, int]:
    data, shift = 0, 1
    while True:
        x = p[i]
        i += 1
        data += (x & 0x7F) * shift
        if x & 0x80:
            return data, i
        shift <<= 7
        data += shift


def apply_patch_copy(source: Path, dest: Path, patch: Path):
    """Applica una patch IPS o BPS (ROM hack, traduzioni) scrivendo SOLO dest: la ROM originale non si tocca."""
    src, p = source.read_bytes(), patch.read_bytes()
    if p[:5] == b"PATCH":
        out, i = bytearray(src), 5
        while p[i:i + 3] != b"EOF":
            off, size = int.from_bytes(p[i:i + 3], "big"), int.from_bytes(p[i + 3:i + 5], "big")
            i += 5
            if size:
                chunk = p[i:i + size]
                i += size
            else:  # RLE
                chunk = p[i + 2:i + 3] * int.from_bytes(p[i:i + 2], "big")
                i += 3
            if len(out) < off + len(chunk):
                out.extend(b"\0" * (off + len(chunk) - len(out)))
            out[off:off + len(chunk)] = chunk
    elif p[:4] == b"BPS1":
        if zlib.crc32(p[:-4]) & 0xFFFFFFFF != int.from_bytes(p[-4:], "little"):
            raise ValueError("patch BPS danneggiata")
        if zlib.crc32(src) & 0xFFFFFFFF != int.from_bytes(p[-12:-8], "little"):
            raise ValueError("la patch BPS e' per un'altra versione della ROM")
        i = 4
        _, i = _bps_num(p, i)
        tsize, i = _bps_num(p, i)
        meta, i = _bps_num(p, i)
        i += meta
        out, sp, tp = bytearray(), 0, 0
        while i < len(p) - 12:
            data, i = _bps_num(p, i)
            cmd, length = data & 3, (data >> 2) + 1
            if cmd == 0:  # SourceRead
                out += src[len(out):len(out) + length]
            elif cmd == 1:  # TargetRead
                out += p[i:i + length]
                i += length
            else:
                d, i = _bps_num(p, i)
                delta = -(d >> 1) if d & 1 else d >> 1
                if cmd == 2:  # SourceCopy
                    sp += delta
                    out += src[sp:sp + length]
                    sp += length
                else:  # TargetCopy: puo' sovrapporsi, byte per byte
                    tp += delta
                    for _ in range(length):
                        out.append(out[tp])
                        tp += 1
        if len(out) != tsize or zlib.crc32(out) & 0xFFFFFFFF != int.from_bytes(p[-8:-4], "little"):
            raise ValueError("risultato della patch BPS non valido")
    else:
        raise ValueError("formato di patch non supportato (solo IPS e BPS)")
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(bytes(out))
    os.replace(tmp, dest)


def _mod_dest(cfg, slug: str) -> tuple[dict, "M.Dest"]:
    m = all_installed(cfg).get(slug)
    if not m:
        raise KeyError(slug)
    base = ports_dir(cfg)
    return m, M.Dest(Path(m["folder"]), (m.get("mods") or {}).get("path") or "mods",
                     base / ".mods" / re.sub(r"[^\w.-]+", "_", slug), base,
                     lambda: all_installed(cfg).get(slug, {}).get("installed_mods") or {},
                     lambda mods: set_manifest(cfg, slug, installed_mods=mods))


def install_mod(cfg, slug: str, mod: dict) -> dict:
    # download risolto a ogni chiamata: i test lo sostituiscono su questo modulo
    return M.install(_mod_dest(cfg, slug)[1], mod, lambda *a, **k: _mod_download(*a, **k))


def set_mod_enabled(cfg, slug: str, mod_id: str, enabled: bool) -> dict:
    m, dest = _mod_dest(cfg, slug)
    return M.set_enabled(dest, mod_id, enabled) or m


def remove_mod(cfg, slug: str, mod_id: str) -> dict:
    return M.remove(_mod_dest(cfg, slug)[1], mod_id)

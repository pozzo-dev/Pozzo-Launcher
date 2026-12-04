"""API dei port PC (ricompilazioni e decomp, catalogo di Quiver): catalogo, installazione, ROM e mod."""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict
from pathlib import Path

from fastapi import Body, HTTPException

from .. import config as C
from .. import platforms as P
from .. import profilecfg as PC
from .. import ports as PT
from .. import i18n as I
from ..library.launcher import LaunchError

# stato dell'installazione/aggiornamento di un port (uno alla volta); lo legge anche il controllo dei lavori in corso
PORT_JOB: dict = {"status": "idle", "log": [], "slug": "", "done": 0, "total": 0}
# aggiornamento del catalogo (~25 pagine lente): riga nella pagina Attivita', cosi' si vede perche' la lista tarda
CATALOG_JOB: dict = {"status": "idle", "log": [], "phase": "", "started": 0, "finished": 0}


def register(app, cfg, lib, launcher, start_store_job):
    """Registra le route /api/ports*. Ritorna port_links(), usata dal dettaglio del gioco."""
    port_job = PORT_JOB  # fuori dalla chiusura: server.py deve sapere se un port si sta scaricando
    start_lock = threading.Lock()
    refresh = {"running": False, "rel": 0.0}  # rel: ultimo controllo delle versioni dei port installati
    port_links: dict = {"key": None, "by_slug": {}, "by_grp": {}, "in_store": {}}

    def _port_links() -> dict:
        """Port <-> ROM della libreria, ricalcolato solo quando cambiano la libreria o il catalogo."""
        from ..cache import Cache
        c = Cache(cfg.cache)
        try:
            cat = PT.with_local(cfg, c.kv_get("ports:catalog") or {})  # con la lista curata e i cataloghi dell'utente
        finally:
            c.close()
        key = (lib.built_at, cat.get("time"), len(lib.games), len(cat.get("items") or []))
        if port_links["key"] != key:
            idx, online = PT.rom_index(lib.games), PT.rom_index(lib.games, online=True)
            by_slug, by_grp, in_store = {}, defaultdict(list), {}
            for e in cat.get("items") or []:
                roms = PT.roms_for(e, idx)
                if not roms:  # ROM non posseduta: la si cerca tra gli store online
                    in_store[e["slug"]] = PT.roms_for(e, online)
                if roms:
                    by_slug[e["slug"]] = roms
                    for g in {r["grp"]: r for r in roms}.values():
                        by_grp[g["grp"]].append({"slug": e["slug"], "name": e["name"]})
            port_links.update(key=key, by_slug=by_slug, by_grp=dict(by_grp), in_store=in_store, catalog=cat)
        return port_links

    def _port_or_404(slug: str) -> dict:
        m = PT.all_installed(cfg).get(slug)
        if not m:
            raise HTTPException(404, "Port non installato")
        return m

    def _port_game_id(slug: str):
        g = lib.by_key.get(f"windows/ports:{slug}")
        return g["id"] if g else None

    def _setup_roms(slug: str, say) -> None:
        """Copia automaticamente le ROM compatibili nella prima installazione."""
        m = PT.all_installed(cfg).get(slug)
        if not m:
            return
        links = _port_links()
        entry = next((x for x in links.get("catalog", {}).get("items") or [] if x["slug"] == slug), {})
        paths = [Path(f) for g in links["by_slug"].get(slug, []) for f in g.get("files") or []]
        for sf in (entry.get("launcher") or {}).get("setupFiles") or []:
            destination = sf.get("destination") or ""
            if not destination or (Path(m["folder"]) / destination).is_file():
                continue
            hit = PT.find_rom(sf, paths)
            if hit:
                PT.setup_rom(Path(m["folder"]), sf, *hit)
                say(f"ROM copiata automaticamente in {destination}")

    def _refresh_ports_store():
        try:
            start_store_job(["ports"])
        except HTTPException:  # store gia' in aggiornamento: il port compare al prossimo aggiornamento
            port_job["log"].append("Aggiorna gli store (Impostazioni › Account) per vederlo nella libreria")

    def _run_port_job(slug: str, fn):
        def progress(done, total):
            port_job.update(done=done, total=total)

        def say(m):
            port_job["log"].append(str(m))
        try:
            fn(progress, say)
            port_job["status"] = "done"
            _refresh_ports_store()
        except Exception as e:
            say(f"Errore: {type(e).__name__}: {e}")
            port_job["status"] = "error"

    def _start_port_job(slug: str, fn):
        with start_lock:  # due installazioni insieme scriverebbero nella stessa cartella dei port
            if port_job["status"] == "running":
                raise HTTPException(409, "C'e' gia' un'installazione in corso")
            port_job.update(status="running", log=[], slug=slug, done=0, total=0)
        threading.Thread(target=_run_port_job, args=(slug, fn), daemon=True).start()
        return port_job

    def _refresh_catalog(force: bool = False):
        """Aggiorna catalogo e versioni dei port installati; la pagina li rilegge quando refreshing torna False.
        Con «aggiorna da solo» attivo installa anche le versioni nuove: la patch la mette il launcher."""
        from ..cache import Cache
        from .. import i18n as I
        c = Cache(cfg.cache)
        job = CATALOG_JOB

        def progress(pages, items):
            job["phase"] = I.tr("s.ports.catalogPage", pages=pages, n=len(items))
            refresh["partial"] = items  # primo download (nessuna copia salvata): la pagina mostra intanto queste
        try:
            if force or not (PT.cached(c) or {}).get("items") or time.time() - (PT.cached(c) or {}).get("time", 0) >= PT.TTL:
                job.update(status="running", log=[], started=time.time(), finished=0, phase=I.tr("s.ports.catalogStart"))
                cat = PT.catalog(c, force=force, progress=progress)  # a catalogo scaduto lo riscarica
                refresh["error"] = cat.get("error")
                job["log"] = [I.tr("s.ports.catalogError", err=cat["error"]) if cat.get("error")
                              else I.tr("s.ports.catalogDone", n=len(cat.get("items") or []))]
                job.update(status="error" if cat.get("error") else "done", phase="", finished=time.time())
            tok = PT._tokens(cfg)
            for m in PT.all_installed(cfg).values():
                PT.update_info(c, m, tok, force)
            if not port_job["status"] == "running":  # ogni port puo' avere la sua scelta; None = impostazione generale
                done = PT.update_all(cfg, c, tok, say=lambda m: port_job["log"].append(str(m)),
                                     default=bool(cfg.app.get("ports_auto_update")))
                if done:
                    _refresh_ports_store()
        except Exception as e:  # rete assente: resta la copia salvata, ma l'errore si vede
            PT.log.warning("Aggiornamento dei port: %s: %s", type(e).__name__, e)
            refresh["error"] = f"{type(e).__name__}: {e}"[:200]
            if CATALOG_JOB["status"] == "running":
                CATALOG_JOB.update(status="error", phase="", finished=time.time(), log=[refresh["error"]])
        finally:
            c.close()
            refresh.update(running=False, rel=time.time(), partial=None)

    def _start_refresh(force: bool = False):
        with start_lock:
            if refresh["running"]:
                return
            refresh["running"] = True
        threading.Thread(target=_refresh_catalog, args=(force,), daemon=True).start()

    @app.get("/api/ports")
    def api_ports(force: int = 0):
        from ..cache import Cache
        c = Cache(cfg.cache)
        try:
            cached = PT.cached(c) or {}
            inst = PT.all_installed(cfg)
            since = time.time() - refresh["rel"]
            # il catalogo (~25 pagine lente) non si scarica MAI dentro la richiesta: la pagina si apre con la copia
            # salvata (o vuota) e si ridisegna a fine aggiornamento. Senza pausa, un catalogo non scaricabile
            # ripartirebbe a ogni apertura e la pagina si ridisegnerebbe in loop
            if force or not cached.get("items") and since >= 60 or (since >= 900 and time.time() - cached.get("time", 0) >= PT.TTL
                                                                   or inst and since >= PT.RELEASE_TTL):
                _start_refresh(bool(force))
            if not cached.get("items") and refresh.get("partial"):  # primo download in corso: le pagine gia' arrivate
                cached = {"time": 0, "items": [i for i in refresh["partial"] if "windows" in (i.get("supportedOS") or [])]}
            cat = PT.with_local(cfg, cached)
            tok = PT._tokens(cfg)
            upd = {s: PT.update_info(c, m, tok, offline=True) for s, m in inst.items()}
        finally:
            c.close()
        links = _port_links()

        def card(e: dict, m: dict | None) -> dict:
            art = e.get("libraryArt") or e.get("art") or {}
            sf = (e.get("launcher") or {}).get("setupFiles") or []
            return {"slug": e["slug"], "name": e.get("name") or e["slug"], "project": e.get("projectName") or "",
                    "description": e.get("description") or "",
                    "consoles": e.get("consoles") or [], "developer": (e.get("developer") or {}).get("name", "")
                    if isinstance(e.get("developer"), dict) else e.get("developer") or "",
                    "cover": art.get("capsule") or e.get("artwork") or "", "hero": art.get("hero") or "",
                    "version": e.get("lastReleaseVersion") or "", "tags": e.get("tags") or [],
                    "type": e.get("projectType") or "port",
                    # decomp/recomp: dalla lista curata, altrimenti dal nome (i recomp lo dicono quasi sempre)
                    "kind": (e.get("pozzo") or {}).get("kind") or ("recomp" if "recomp" in " ".join(
                        [e["slug"], e.get("name") or "", e.get("projectName") or ""]).lower() else ""),
                    "pozzo": {k: v for k, v in (e.get("pozzo") or {}).items() if k in ("setup", "first_run", "reveal", "site")},
                    "verified": ((e.get("verified") or {}).get("version") or ""),
                    "recommended": e.get("recommended") or 0, "broken": e.get("reportBroken") or 0,
                    "issues": e.get("reportIssues") or 0, "setup": sf, "mods": bool((e.get("launcher") or {}).get("mods")),
                    "roms": [{"id": g["id"], "title": g["title"], "platform": g["platform"], "file": (g.get("files") or [""])[0],
                              "verify": g.get("verify") or ""}
                             for g in links["by_slug"].get(e["slug"], [])],
                    "in_store": [{"id": g["id"], "title": g["title"], "platform": g["platform"]}
                                 for g in links["in_store"].get(e["slug"], [])],
                    "installed": {"version": m.get("version") or "", "exe": m.get("exe") or "", "folder": m["folder"],
                                  "manual": bool(m.get("manual")), "skip": m.get("skip"), "game_id": _port_game_id(e["slug"]),
                                  "sha256": bool(m.get("sha256")), "repository": m.get("repository") or "", "repo_url": PT.project_url(m),
                                  **upd.get(e["slug"], {})} if m else None}
        items = [card(e, inst.get(e["slug"])) for e in cat.get("items") or []]
        known = {e["slug"] for e in cat.get("items") or []}
        items += [card({**m, "slug": s}, m) for s, m in inst.items() if s not in known]  # aggiunti a mano
        names = {p.id: p.name for p in P.PLATFORMS.values()}
        consoles = {cid: names.get(PT.platform_of(cid) or "", {"pc": "PC (DOS e vecchi giochi)", "mobile": "Mobile", "cdi": "Philips CD-i", "ps5": "PlayStation 5"}.get(cid, cid))
                    for i in items for cid in i["consoles"]}
        return {"items": items, "time": cat.get("time"), "error": refresh.get("error"), "stale": bool(cat.get("items")),
                "consoles": consoles, "dir": str(PT.ports_dir(cfg)), "token": bool(PT._token(cfg)), "tokens": {k: bool(v) for k, v in PT._tokens(cfg).items()},
                "short_dir": cfg.app.get("ports_short_dir") or "",
                "auto": bool(cfg.app.get("ports_auto_update")), "refreshing": refresh["running"]}

    @app.get("/api/ports/refreshing")
    def api_ports_refreshing():
        return {"refreshing": refresh["running"], "partial": len(refresh.get("partial") or [])}

    @app.get("/api/ports/job")
    def api_ports_job():
        return port_job

    @app.post("/api/ports/install")
    def api_ports_install(body: dict = Body(...)):
        slug, tag = str(body.get("slug") or ""), str(body.get("tag") or "")
        from ..cache import Cache

        def run(progress, say):
            _backup_saves(slug, say)
            c = Cache(cfg.cache)
            try:
                PT.install(cfg, c, slug, progress, say, tag=tag)
                _setup_roms(slug, say)
            finally:
                c.close()
        return _start_port_job(slug, run)

    def _backup_saves(slug: str, say):
        """Prima di cambiare versione: copia dei salvataggi (file dell'utente nella cartella + percorsi scelti a mano,
        anche fuori, es. %LOCALAPPDATA%). Se non riesce l'aggiornamento continua: la cartella vecchia resta in .backup."""
        m = PT.all_installed(cfg).get(slug)
        if not m:
            return
        from ..library import saves as SV
        key = f"windows/ports:{slug}"
        try:
            paths = PT.user_files(Path(m["folder"]), m) + [Path(x) for x in SV.resolved_manual(cfg, key)]                 + [Path(os.path.expandvars(x)) for x in m.get("saves") or [] if Path(os.path.expandvars(x)).exists()]
            if paths and SV.backup(cfg, key, m.get("name") or slug, paths, "prima-aggiornamento"):
                say("Salvataggi copiati prima dell'aggiornamento")
        except Exception as e:
            say(f"Copia dei salvataggi non riuscita ({type(e).__name__}: {e}): resta la copia della cartella")

    @app.get("/api/ports/{slug}/versions")
    def api_port_versions(slug: str):
        """Release installabili (con note) e versioni precedenti tenute per tornare indietro."""
        m = _port_or_404(slug)
        from ..cache import Cache
        rels = []
        if m.get("repository"):
            try:
                rels = PT.releases(m.get("provider"), m["repository"], PT._tokens(cfg))
            except Exception as e:  # rete o limite GitHub: restano le versioni tenute
                raise HTTPException(502, f"{type(e).__name__}: {e}"[:200])
        flt = m.get("asset_filter") or ""
        return {"current": m.get("version") or "", "pin": m.get("pin") or "", "auto": m.get("auto"),
                "kept": PT.versions_kept(cfg, slug), "manual": bool(m.get("manual")),
                "releases": [{"tag": r["tag"], "prerelease": r["prerelease"], "notes": r.get("notes") or "",
                              "url": r.get("url") or ""} for r in rels if PT.pick_release([r], flt)]}

    @app.post("/api/ports/{slug}/rollback")
    def api_port_rollback(slug: str, body: dict = Body(...)):
        _port_or_404(slug)
        version = str(body.get("version") or "")

        def run(progress, say):
            _backup_saves(slug, say)
            PT.rollback(cfg, slug, version, say)
        return _start_port_job(slug, run)

    @app.post("/api/ports/{slug}/prefs")
    def api_port_prefs(slug: str, body: dict = Body(...)):
        """Aggiornamento automatico per questo port (true/false/null = impostazione generale) e sblocco della versione."""
        _port_or_404(slug)
        vals = {}
        if "auto" in body:
            if body["auto"] not in (True, False, None):
                raise HTTPException(400, "Valore non valido")
            vals["auto"] = body["auto"]
        if "pin" in body and not body["pin"]:
            vals["pin"] = None  # bloccare si fa installando una versione scelta
        PT.set_manifest(cfg, slug, **vals)
        return {"ok": True}

    @app.post("/api/ports/manual")
    def api_ports_manual(body: dict = Body(...)):
        """Port non in catalogo: da una cartella gia' scaricata o da un repository GitHub (utente/progetto)."""
        name, console = (body.get("name") or "").strip(), (body.get("console") or "").strip()
        consoles = [console] if console else []
        if body.get("folder"):
            try:
                m = PT.add_folder(cfg, body["folder"].strip().strip('"'), name, consoles)
            except ValueError as e:
                raise HTTPException(400, str(e))
            _refresh_ports_store()
            return m
        repo = (body.get("repo") or "").strip()
        return _start_port_job(repo, lambda progress, say: PT.add_repo(cfg, repo, name, consoles, progress, say))

    @app.get("/api/ports/{slug}")
    def api_port(slug: str):
        """Dettaglio di un port installato: eseguibili, ROM richieste (con la ROM della libreria che va bene)."""
        m = _port_or_404(slug)
        e = next((x for x in _port_links().get("catalog", {}).get("items") or [] if x["slug"] == slug), {})
        return {**m, "candidates": PT.exe_candidates(Path(m["folder"]), m.get("preferred")),
                "path": PT.path_problem(cfg, m),
                "setup": [{"id": sf.get("id"), "label": sf.get("label") or sf.get("id"),
                           "destination": sf.get("destination"),
                           "present": (Path(m["folder"]) / sf.get("destination", "")).is_file(),
                           "accepted": [a.get("label") or "" for a in sf.get("accepted") or []]}
                          for sf in (e.get("launcher") or {}).get("setupFiles") or []],
                "user_files": len(PT.user_files(Path(m["folder"]), m)),
                "mods": bool(m.get("mods")), "installed_mods": m.get("installed_mods") or {}}

    @app.post("/api/ports/{slug}/update")
    def api_port_update(slug: str):
        m = _port_or_404(slug)
        if m.get("manual"):
            if not m.get("repository"):
                raise HTTPException(400, "Questo port non e' legato a un repository")
            return _start_port_job(slug, lambda progress, say: PT.add_repo(cfg, m["repository"], m.get("name", ""),
                                                                          m.get("consoles"), progress, say,
                                                                          provider=m.get("provider") or "github"))
        return api_ports_install({"slug": slug})

    @app.post("/api/ports/{slug}/play")
    def api_port_play(slug: str, body: dict = Body(default={})):
        """Avvia il port direttamente dal catalogo, anche prima del refresh della libreria."""
        m = _port_or_404(slug)
        folder = Path(m["folder"]).resolve()
        exe = (folder / (m.get("exe") or "")).resolve()
        if not m.get("exe") or folder not in exe.parents or not exe.is_file():
            raise HTTPException(409, "Questo port non ha un eseguibile avviabile")
        mode = PT.window_mode(cfg, slug, body)
        if not mode:
            return {"ask": "window"}
        try:
            launcher.launch_pc(f"windows/ports:{slug}", m.get("name") or slug,
                               {"type": "exe", "target": str(exe), "args": [], "cwd": str(folder), "window": mode,
                                "env": PT.LAUNCH_ENV},
                               str(folder), "Port e app", slug)
        except LaunchError as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    @app.post("/api/ports/{slug}/exe")
    def api_port_exe(slug: str, body: dict = Body(...)):
        m = _port_or_404(slug)
        if body.get("exe") not in PT.exe_candidates(Path(m["folder"]), m.get("preferred")):
            raise HTTPException(400, "Eseguibile non valido")
        PT.set_manifest(cfg, slug, exe=body["exe"])
        _refresh_ports_store()
        return {"ok": True}

    @app.post("/api/ports/{slug}/window")
    def api_port_window(slug: str, body: dict = Body(...)):
        """Modalita' della finestra salvata per l'avvio («» = chiedere ogni volta)."""
        _port_or_404(slug)
        if body.get("window") not in ("", *PT.WINDOW_MODES):
            raise HTTPException(400, "Modalita' non valida")
        PT.set_manifest(cfg, slug, window=body["window"] or None)
        return {"ok": True}

    @app.post("/api/ports/{slug}/skip")
    def api_port_skip(slug: str, body: dict = Body(...)):
        _port_or_404(slug)
        PT.set_manifest(cfg, slug, skip=body.get("version") or None)
        return {"ok": True}

    @app.post("/api/ports/{slug}/short-path")
    def api_port_short_path(slug: str):
        """Sposta il port in una cartella breve (dati compresi) quando il percorso supera il limite del port."""
        m = _port_or_404(slug)
        if not PT.path_problem(cfg, m):
            raise HTTPException(400, "Il percorso di questo port va gia' bene")
        return _start_port_job(slug, lambda progress, say: PT.move_short(cfg, slug, say))

    @app.post("/api/ports/{slug}/uninstall")
    def api_port_uninstall(slug: str):
        _port_or_404(slug)
        if launcher.running().get("status") in ("starting", "running") and launcher.running().get("key") == f"windows/ports:{slug}":
            raise HTTPException(409, "Chiudi il gioco prima di disinstallarlo")
        try:
            PT.uninstall(cfg, slug)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        _refresh_ports_store()
        return {"ok": True}

    @app.post("/api/ports/{slug}/rom")
    def api_port_rom(slug: str, body: dict = Body(...)):
        """Prima configurazione: copia nella cartella del port la ROM della libreria (o il file scelto, `path`)
        con l'hash richiesto; una ROM N64 .v64/.n64 viene convertita in .z64."""
        m = _port_or_404(slug)
        links = _port_links()
        e = next((x for x in links.get("catalog", {}).get("items") or [] if x["slug"] == slug), {})
        sf = next((x for x in (e.get("launcher") or {}).get("setupFiles") or [] if x.get("id") == body.get("id")), None)
        if not sf:
            raise HTTPException(404, "File richiesto sconosciuto")
        if body.get("path"):  # file scelto a mano: vale lo stesso controllo dell'hash
            pick = Path(str(body["path"]).strip().strip('"'))
            if not pick.is_file():
                raise HTTPException(400, I.tr("s.ports.romPickMissing"))
            paths = [pick]
        else:
            paths = [Path(f) for g in links["by_slug"].get(slug, []) for f in g.get("files") or []]
        if not paths:
            raise HTTPException(404, "Nella libreria non c'e' la ROM di questo gioco")
        hit = PT.find_rom(sf, paths)
        if not hit:
            want = ", ".join(a.get("label") for a in sf.get("accepted") or [] if a.get("label")) or "quella indicata dal port"
            raise HTTPException(400, f"Le ROM della libreria non sono la versione richiesta ({want}): l'hash non corrisponde")
        try:
            dst = PT.setup_rom(Path(m["folder"]), sf, *hit)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"path": str(dst), "from": str(hit[0]) + (f" › {hit[1]}" if hit[1] else "")}

    @app.post("/api/ports-settings")
    def api_ports_settings(body: dict = Body(...)):
        vals = {}
        if "dir" in body:
            d = (body.get("dir") or "").strip().strip('"')
            if d and not Path(d).is_absolute():
                raise HTTPException(400, "Indica un percorso completo (es. D:\\Ports)")
            vals["ports_dir"] = d or None
        for field, key in (("token", "github_token"), ("gitlab_token", "gitlab_token"), ("forgejo_token", "forgejo_token")):
            if field in body:
                PC.set(cfg, key, (body.get(field) or "").strip() or None)  # per profilo
        if "auto" in body:
            vals["ports_auto_update"] = bool(body.get("auto"))
        if "short_dir" in body:
            d = (body.get("short_dir") or "").strip().strip('"')
            if d and not Path(d).is_absolute():
                raise HTTPException(400, "Indica un percorso completo (es. C:\\PortsBreve)")
            vals["ports_short_dir"] = d or None
        C.save_settings(cfg, app=vals)
        if "ports_dir" in vals:
            _refresh_ports_store()
        return {"dir": str(PT.ports_dir(cfg)), "token": bool(PT._token(cfg)), "tokens": {k: bool(v) for k, v in PT._tokens(cfg).items()}, "auto": bool(cfg.app.get("ports_auto_update")),
                "short_dir": cfg.app.get("ports_short_dir") or ""}

    return _port_links

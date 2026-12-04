"""Giochi aggiunti a mano."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException

from ... import stores as STORES
from ...library.build import build
from ...stores.manual import exe_title
from ... import i18n as I


def build_router(ctx) -> APIRouter:
    cfg, events, lib, user = ctx.cfg, ctx.events, ctx.lib, ctx.user
    router = APIRouter()

    @router.post("/api/manual")
    def api_manual_add(body: dict = Body(...)):
        import shlex
        if body.get("kind") == "browser":
            return _add_browser_game(body)
        exe = (body.get("exe") or "").strip().strip('"')
        if not exe or not Path(exe).is_file():
            raise HTTPException(400, I.tr("s.manual.select_exe"))
        title = (body.get("title") or "").strip() or exe_title(Path(exe))
        args = [a.strip('"') for a in shlex.split(body.get("args") or "", posix=False)]
        kind = "app" if body.get("kind") == "app" else "game"
        mid = user.add_manual(title, exe, args, (body.get("cwd") or "").strip(), kind)
        return _refresh_manual(mid)

    @router.get("/api/manual/title")
    def api_manual_title(exe: str):
        """Titolo proposto nella finestra «Aggiungi gioco» appena si sceglie l'exe (modificabile)."""
        p = Path(exe.strip().strip('"'))
        return {"title": exe_title(p) if p.suffix and p.is_file() else p.stem}

    def _add_browser_game(body: dict):
        """Gioco browser: URL http/https pubblico; titolo e metadati (Open Graph) letti dalla pagina.
        Se la pagina non e' raggiungibile il gioco si aggiunge lo stesso e l'errore torna in `warning`."""
        from urllib.parse import urlsplit
        from ...webmeta import WebMetaError, fetch_meta, validate_url
        try:
            url = validate_url(body.get("url") or "")
        except WebMetaError as e:
            raise HTTPException(400, str(e))
        meta, warning = {}, None
        try:
            meta = fetch_meta(url)
        except WebMetaError as e:
            warning = I.tr("s.manual.meta_unread", err=str(e))
        title = (body.get("title") or "").strip() or meta.get("title") or urlsplit(url).hostname
        mid = user.add_manual(title, url, [], "", "browser", meta)
        return {**_refresh_manual(mid), "warning": warning}

    def _manual_id(gid: int) -> int:
        """Numero nei dati utente del gioco a mano `gid` (id della libreria: la griglia non conosce la chiave)."""
        g = lib.get(gid)
        if g.get("store") != "manual":
            raise HTTPException(400, I.tr("s.manual.notManual"))
        return int(g["key"].split(":", 1)[1])

    @router.delete("/api/manual/{gid}")
    def api_manual_delete(gid: int):
        user.delete_manual(_manual_id(gid))
        return _refresh_manual()

    @router.patch("/api/manual/{gid}")
    def api_manual_rename(gid: int, body: dict = Body(...)):
        """Titolo scelto a mano: copertina e metadati si cercano di nuovo con il nome nuovo."""
        title = str(body.get("title") or "").strip()[:200]
        if not title:
            raise HTTPException(400, I.tr("s.manual.titleEmpty"))
        mid = _manual_id(gid)
        user.rename_manual(mid, title)
        # le immagini trovate col vecchio nome (forse sbagliate) si cercano di nuovo; l'icona viene dall'exe e resta
        from ...cache import Cache
        cache = Cache(cfg.cache)
        try:
            snap = cache.kv_get(STORES.snap_key("manual")) or []
            for s in snap:
                if s["id"] == str(mid):
                    s["media"] = {k: v for k, v in (s.get("media") or {}).items() if k == "icon"}
            cache.kv_set(STORES.snap_key("manual"), snap)
            for kind in ("cover", "hero", "logo", "header"):
                for f in (cache.media_dir / "windows" / kind).glob(f"manual_{mid}.*"):
                    f.unlink(missing_ok=True)
        finally:
            cache.close()
        return _refresh_manual(mid)

    @router.post("/api/manual/dedupe")
    def api_manual_dedupe():
        removed = user.dedupe_manual()
        if removed:
            _refresh_manual()
        return {"removed": removed}

    manual_busy = {"n": 0}
    # riga nella pagina Attivita': si vede che la ricerca e' in corso e cosa non si e' trovato
    manual_job: dict = {"status": "idle", "log": [], "phase": "", "started": 0, "finished": 0}

    @router.get("/api/manual/state")
    def api_manual_state():
        """True finche' copertina e metadati dei giochi appena aggiunti a mano sono in cerca."""
        return {"busy": manual_busy["n"] > 0}

    def _refresh_manual(new_id: int | None = None):
        """Giochi aggiunti a mano: il gioco entra subito in libreria (aggiornamento solo delle voci a mano,
        senza riscansionare le ROM); copertina e metadati si cercano dopo, in background, solo per quel gioco."""
        import asyncio
        from ...cache import Cache
        from ...library.build import update_manual
        from ...stores import meta

        def apply():
            if not update_manual(cfg):  # libreria mai costruita: serve la costruzione completa
                build(cfg)
            lib.load()
            events.emit("library_built", {})

        def say(msg):
            manual_job["log"] = [*manual_job["log"][-49:], str(msg)]

        def refresh(images: bool, key: str | None = None, log=lambda m: None):
            cache = Cache(cfg.cache)
            try:
                asyncio.run(STORES.refresh(cfg, cache, log=log, only=["manual"], images=images))
                if not key:
                    return None
                meta.search(cfg, cache, log=log, only_keys={key})  # database offline: veloce
                snap = next((s for s in cache.kv_get(STORES.snap_key("manual")) or [] if s["id"] == str(new_id)), {})
                return [w for w, ok in (("s.manual.wCover", (snap.get("media") or {}).get("cover")),
                                        ("s.manual.wMeta", (cache.kv_get("storemeta:" + key) or {}).get("found"))) if not ok]
            finally:
                cache.close()

        def later(key, title):
            try:
                missing = refresh(True, key, say)
                apply()
                say(I.tr("s.manual.jobMissing", title=title, missing=", ".join(I.tr(w) for w in missing)) if missing
                    else I.tr("s.manual.jobFound", title=title))
            except Exception as e:  # il gioco e' gia' in libreria: la ricerca dei dati puo' fallire senza danni
                say(I.tr("s.manual.jobError", title=title, err=f"{type(e).__name__}: {e}"))
                manual_job["failed"] = True
            finally:
                manual_busy["n"] -= 1
                if not manual_busy["n"]:
                    manual_job.update(status="error" if manual_job.pop("failed", False) else "done",
                                      phase="", finished=time.time())

        refresh(False)
        apply()
        key = f"windows/manual:{new_id}" if new_id else None
        if key:
            title = next((m["title"] for m in user.manual_games() if m["id"] == new_id), key)
            if not manual_busy["n"]:
                manual_job.update(status="running", log=[], started=time.time(), finished=0)
            manual_busy["n"] += 1
            manual_job["phase"] = I.tr("s.manual.jobSearching", title=title)
            say(manual_job["phase"])
            threading.Thread(target=later, args=(key, title), daemon=True).start()
        return {"ok": True, "key": key}

    vars(ctx).update(_refresh_manual=_refresh_manual, manual_job=manual_job)
    return router

"""Giochi PC aggiunti a mano (qualsiasi .exe) e giochi browser (URL): salvati nei dati utente, non toccati dalle ricostruzioni."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from .base import StoreGame, StoreProvider

# cartelle che non dicono il nome del gioco (Unreal: Gioco/Binaries/Win64/x.exe)
_GENERIC = {"bin", "bin32", "bin64", "binaries", "win32", "win64", "x64", "x86", "x86_64", "windows", "game", "games",
            "release", "shipping", "app", "application", "desktop", "downloads", "programs", "program files",
            "program files (x86)", "common", "steamapps", "giochi"}
# ProductName dei motori/compilatori, non del gioco
_ENGINE = re.compile(r"^(unity|unreal|ue4|ue5|godot|electron|nw\.js|microsoft)\b", re.I)


def _product_name(exe: Path) -> str:
    """ProductName dalle informazioni di versione dell'exe (solo Windows), '' se manca."""
    if sys.platform != "win32":
        return ""
    import ctypes
    try:
        v = ctypes.windll.version
        size = v.GetFileVersionInfoSizeW(str(exe), None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not v.GetFileVersionInfoW(str(exe), 0, size, buf):
            return ""
        p, n = ctypes.c_void_p(), ctypes.c_uint()
        langs = ["040904b0", "040904e4", "000004b0"]
        if v.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(p), ctypes.byref(n)) and n.value >= 4:
            lang, cp = ctypes.cast(p, ctypes.POINTER(ctypes.c_ushort * 2)).contents
            langs.insert(0, f"{lang:04x}{cp:04x}")
        for lc in langs:
            if v.VerQueryValueW(buf, f"\\StringFileInfo\\{lc}\\ProductName", ctypes.byref(p), ctypes.byref(n)) and n.value:
                return ctypes.wstring_at(p, n.value).strip("\0 ").strip()
    except (OSError, AttributeError, ValueError):
        pass
    return ""


def exe_title(exe: Path) -> str:
    """Titolo proposto per un .exe aggiunto a mano: il nome del prodotto scritto nell'exe, altrimenti la prima cartella
    sopra che non sia generica (Binaries, Win64...), altrimenti il nome del file. Il nome dell'exe da solo
    ('RiftApart') spesso non si trova nei database."""
    name = _product_name(exe)
    if name and not _ENGINE.match(name) and len(name) <= 80:
        return name
    for d in exe.parents:
        if d.name and d.name.lower() not in _GENERIC:
            return re.sub(r"\s+", " ", d.name.replace("_", " ")).strip()
        if not d.name:  # radice del disco
            break
    return exe.stem


class Manual(StoreProvider):
    id = "manual"
    name = "Aggiunti a mano"

    def detected(self) -> bool:
        return True

    def account(self) -> dict:
        return {"connected": True}

    async def fetch(self) -> list[StoreGame]:
        from ..library.userdata import UserData
        ud = UserData(Path(self.cfg.cache) / "userdata.db")
        games = []
        for m in ud.manual_games():
            if m["kind"] == "browser":  # exe = URL; si apre nel browser predefinito come un URI di store
                meta = m.get("meta") or {}
                games.append(StoreGame(
                    store=self.id, id=str(m["id"]), title=m["title"], installed=True, page=m["exe"],
                    description=meta.get("description") or "", images={"cover": meta["image"]} if meta.get("image") else {},
                    owner=m.get("profile") or "", launch={"type": "uri", "target": m["exe"]}))
                continue
            exe = Path(m["exe"])
            games.append(StoreGame(
                store=self.id, id=str(m["id"]), title=m["title"], installed=exe.exists(), install_dir=str(exe.parent),
                kind=m["kind"], owner=m.get("profile") or "",
                launch={"type": "exe", "target": str(exe), "args": m["args"], "cwd": m.get("cwd") or str(exe.parent)}))
        return games

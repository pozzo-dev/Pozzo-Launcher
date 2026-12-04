"""Prepara l'app per le TV: cartelle webOS (LG) e Tizen (Samsung) e, se ci sono gli strumenti, i pacchetti.

    python tv/build.py                 -> dist/tv/webos, dist/tv/tizen (+ .ipk / .wgt se trova ares-package / tizen)
    python tv/build.py --no-package    -> solo le cartelle

Pacchetti: .ipk con webOS CLI (ares-package); .wgt con Tizen Studio CLI (tizen package), che richiede un profilo di
certificati Samsung: il suo nome va in POZZO_TIZEN_PROFILE. Installazione: vedi docs (telefono-streaming.md, «App per la TV»).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))


def version() -> str:
    from pozzo import __version__
    return __version__


def icons(dest: Path, sizes: dict[str, int]):
    from PIL import Image
    with Image.open(ROOT / "pozzo" / "app" / "static" / "m" / "icon.png") as im:
        for name, px in sizes.items():
            im.convert("RGBA").resize((px, px), Image.LANCZOS).save(dest / name)


def build(out: Path) -> dict[str, Path]:
    v = version()
    dirs = {"webos": out / "webos", "tizen": out / "tizen"}
    for kind, d in dirs.items():
        shutil.rmtree(d, ignore_errors=True)
        shutil.copytree(HERE / "shell", d)
        text = (HERE / kind / ("appinfo.json" if kind == "webos" else "config.xml")).read_text(encoding="utf-8")
        (d / ("appinfo.json" if kind == "webos" else "config.xml")).write_text(text.replace("{VERSION}", v), encoding="utf-8")
    icons(dirs["webos"], {"icon.png": 80, "largeIcon.png": 130})
    icons(dirs["tizen"], {"icon.png": 117})
    return dirs


def package(out: Path, dirs: dict[str, Path]):
    if shutil.which("ares-package"):
        subprocess.run(["ares-package", str(dirs["webos"]), "-o", str(out)], check=True)
    else:
        print("ares-package non trovato (webOS CLI): cartella pronta in", dirs["webos"])
    prof = os.environ.get("POZZO_TIZEN_PROFILE")
    if shutil.which("tizen") and prof:
        subprocess.run(["tizen", "package", "-t", "wgt", "-s", prof, "-o", str(out), "--", str(dirs["tizen"])], check=True)
    else:
        print("tizen CLI o POZZO_TIZEN_PROFILE mancanti: cartella pronta in", dirs["tizen"])


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(ROOT / "dist" / "tv"))
    ap.add_argument("--no-package", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    dirs = build(out)
    if not a.no_package:
        package(out, dirs)


if __name__ == "__main__":
    main()

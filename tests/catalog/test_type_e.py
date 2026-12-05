"""Test del parser type_e (BlueRoms: schede a griglia + paginazione + magnet base64). Nessuna rete.

Esegui: PYTHONUTF8=1 python tests/catalog/test_type_e.py
"""

import asyncio
import base64
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from pozzo import catalog  # noqa: E402
from pozzo.cache import Cache  # noqa: E402

PAGE1 = """<html><body>
<div class="card">
  <div class="card-image"><a href="/game/switch2/donkey_kong_bananza"><img src="/static/game/5662/imgs/covers/cover1.jpg" alt="cover"/></a></div>
  <h4 class="card-title"><a href="/game/switch2/donkey_kong_bananza">Donkey Kong Bananza</a></h4>
  <p class="card-text"><strong>Platform:</strong> <a href="/switch2">Nintendo Switch 2</a><br/>
  <strong>Size:</strong> 8.5GiB<br/><strong>Release Date:</strong> 2025-07-17</p>
</div>
<div class="card">
  <h4 class="card-title"><a href="/game/switch2/mario_kart_world">Mario Kart World</a></h4>
  <p class="card-text"><strong>Platform:</strong> <a href="/switch2">Nintendo Switch 2</a><br/>
  <strong>Size:</strong> 21.9GiB</p>
</div>
<ul class="pagination">
  <li><a href="#">«</a></li>
  <li><a href="/switch2?page=1&ord=desc&at=score">1</a></li>
  <li><a href="/switch2?page=2&ord=desc&at=score">2</a></li>
  <li><a href="/switch2?page=2&ord=desc&at=score">»</a></li>
</ul>
</body></html>
"""

PAGE2 = """<html><body>
<div class="card">
  <h4 class="card-title"><a href="/game/switch2/orbitals">Orbitals</a></h4>
  <p class="card-text"><strong>Size:</strong> 1.5GiB</p>
</div>
<ul class="pagination">
  <li><a href="/switch2?page=1&ord=desc&at=score">«</a></li>
  <li><a href="/switch2?page=2&ord=desc&at=score">2</a></li>
  <li><a href="#">»</a></li>
</ul>
</body></html>
"""

GAME_HTML = '<a class="btn btn-lg btn-primary" href="/download/gAAAAABrTestToken">Download Now</a>'
MAGNET = "magnet:?xt=urn:btih:aef5beab822df944f1af196c3c42d10750b7474f&dn=Donkey%20Kong%20Bananza"
DL_HTML = f'<button id="magnet-button" data-link="{base64.b64encode(MAGNET.encode()).decode()}">Download</button>'


def test_parse_and_detect():
    assert catalog.detect_kind(PAGE1) == "type_e"
    items, total = catalog.parse_type_e_index(PAGE1, "https://www.blueroms.ws/switch2")
    assert total == 2, total
    assert len(items) == 2, items
    assert items[0]["name"] == "Donkey Kong Bananza"
    assert items[0]["url"] == "https://www.blueroms.ws/game/switch2/donkey_kong_bananza"
    assert items[0]["size"] == int(8.5 * 1024**3)
    assert items[0]["cover"] == "https://www.blueroms.ws/static/game/5662/imgs/covers/cover1.jpg"
    assert "cover" not in items[1]
    assert catalog.next_page_url(PAGE1, "https://www.blueroms.ws/switch2") == "https://www.blueroms.ws/switch2?page=2&ord=desc&at=score"
    assert catalog.next_page_url(PAGE2, "https://www.blueroms.ws/switch2?page=2&ord=desc&at=score") is None
    assert catalog.blueroms_download_url(GAME_HTML, "https://www.blueroms.ws/game/switch2/donkey_kong_bananza") == "https://www.blueroms.ws/download/gAAAAABrTestToken"
    assert catalog.blueroms_decode_magnet(DL_HTML) == MAGNET
    print("ok  type_e: parser, detect_kind, next_page_url e magnet base64")


def test_fetch_type_e():
    orig_get, orig_delay = catalog._get_page, catalog.PAGE_DELAY
    pages = {
        "https://www.blueroms.ws/switch2": PAGE1,
        "https://www.blueroms.ws/switch2?page=2&ord=desc&at=score": PAGE2,
    }

    async def fake_get(cfg, cache, client, pid, url, log=print):
        return pages[url]

    catalog._get_page = fake_get
    catalog.PAGE_DELAY = (0, 0)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Cache(Path(tmp))
            try:
                plat = SimpleNamespace(id="switch2", name="Switch 2", exts={"nsp", "xci"})
                entries = asyncio.run(catalog.fetch(SimpleNamespace(catalog_options={}), cache, None, plat,
                                                    "https://www.blueroms.ws/switch2", log=lambda *_: None))
                assert [e["name"] for e in entries] == ["Donkey Kong Bananza", "Mario Kart World", "Orbitals"], entries
                info = catalog.cached_info(cache, "switch2", "https://www.blueroms.ws/switch2")
                assert info["type"] == "type_e" and len(info["entries"]) == 3, info

                # Anche se la console aveva type="type_c" fissato (es. da NXBrew), rileva type_e
                entries2 = asyncio.run(catalog.fetch(SimpleNamespace(catalog_options={"switch2": {"type": "type_c"}}),
                                                     cache, None, plat, "https://www.blueroms.ws/switch2",
                                                     log=lambda *_: None))
                assert [e["name"] for e in entries2] == ["Donkey Kong Bananza", "Mario Kart World", "Orbitals"], entries2
            finally:
                cache.close()
    finally:
        catalog._get_page, catalog.PAGE_DELAY = orig_get, orig_delay
    print("ok  type_e: fetch paginato e cache")


if __name__ == "__main__":
    test_parse_and_detect()
    test_fetch_type_e()
    print("TUTTI I TEST OK")

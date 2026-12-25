import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_radar_site import SYNTH, client, cluster, digest, publish_digests, settings  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "web" / "static" / "radar-live.js"
NODE = shutil.which("node")


def test_scripts_use_dom_apis_and_survive_blocked_storage():
    for name in ("radar-live.js", "radar-home.js", "radar-library.js", "radar-ask.js", "radar-agent.js", "radar-upgrade.js"):
        js = (JS.parent / name).read_text(encoding="utf-8")
        assert "innerHTML" not in js and "eval(" not in js and "document.write" not in js, name
        assert "localStorage" not in js or "catch" in js, name


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_filter_follows_my_libraries_or_else_the_ones_radar_follows():
    script = ("const m = require('./web/static/radar-live.js'), t = {'pypi:mcp': 'mcp', 'npm:sdk': 'mcp', 'pypi:openai': 'openai'};"
              "console.log(JSON.stringify([m.wantedTags(t, null), m.wantedTags(t, ['pypi:openai', 'pypi:gone']), m.wantedTags(t, ['pypi:gone']),"
              " m.matches(['a', 'mcp'], ['mcp']), m.matches([], ['mcp']), m.matches(['a'], [])]))")
    out = subprocess.run([NODE, "-e", script], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [{"tags": ["mcp", "openai"], "own": 0}, {"tags": ["openai"], "own": 1}, {"tags": ["mcp", "openai"], "own": 0},
                               True, False, False]


def test_the_digest_page_carries_the_markup_the_script_needs(settings):
    publish_digests(settings.data_root, digest(clusters=[cluster("c1"), cluster("c2", "minor", synthesis=None)]))
    c = client(settings)
    html = c.get("/digest").text
    assert re.search(r'<script src="/static/radar-live.js[^"]*"></script>', html)
    for part in ('id="only"', 'id="only-label"', 'id="only-choose"', 'id="only-box"', 'id="n-small"', 'id="top-none"', 'id="lib-tags"'):
        assert part in html, part
    assert 'data-affects="mcp"' in html and 'data-affects=""' in html
    assert c.get("/static/radar-live.js").status_code == 200

"""Static checks on the page: it must know about every amplifier and metric the engine has."""

import re
from pathlib import Path

import pytest

import circuit_sizer
from circuit_sizer.spec import METRICS
from circuit_sizer.topologies import TOPOLOGIES

PAGE = (Path(circuit_sizer.__file__).parent / "web" / "index.html").read_text()


@pytest.mark.parametrize("key", TOPOLOGIES)
def test_schematic_places_every_device(key):
    start = re.search(rf"(LAYOUT\.{key} = |^  {key}: ){{", PAGE, re.MULTILINE).start()
    placed = re.search(r"at: \{(.*?)\}", PAGE[start:], re.DOTALL).group(1)
    top = TOPOLOGIES[key]
    devices = top.build({v.name: v.lo for v in top.variables}).devices
    assert set(re.findall(r"\b(M\d+):", placed)) == {d.name for d in devices}


def test_page_shows_every_metric():
    table = re.search(r"const M = \{(.*?)\n\};", PAGE, re.DOTALL).group(1)
    directions = dict(re.findall(r"^  (\w+): .*?dir: \"(\w+)\"", table, re.MULTILINE))
    assert directions == {k: m[1] for k, m in METRICS.items()}


def test_page_explains_every_metric_and_amplifier():
    for name, keys in (("MEANS", METRICS), ("ABOUT", TOPOLOGIES)):
        block = re.search(rf"const {name} = \{{(.*?)\n\}};", PAGE, re.DOTALL).group(1)
        assert set(re.findall(r"^  (\w+): \"", block, re.MULTILINE)) == set(keys)


def test_page_works_offline():
    page = re.sub(r"<a href=[^>]*>", "", PAGE)  # a link the reader may follow loads nothing
    assert not re.findall(r"(?:src|href|url)\s*[=(]\s*[\"']?https?:", page)

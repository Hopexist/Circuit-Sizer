"""Transistor models. Built-in generic cards, and optionally SkyWater's open SKY130.

SKY130 is not shipped here. `circuit-sizer get-sky130` downloads the published `sky130` wheel
(Apache-2.0) and converts its 1.8 V transistors once: every expression becomes a number and
every geometry bin its own card, so a deck carries only the few bins its devices use.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from functools import lru_cache
from pathlib import Path

GENERIC = Path(__file__).parent / "models" / "generic180.lib"
WHEEL = "sky130==1.0.0"
WHEEL_SHA256 = "adbea1689f37e7180c61a675c3f567ea3325968c497b0a2de4e8b42fb7328816"
MAX_WIDTH = 99.9e-6  # the widest SKY130 model bin; wider devices are split into parallel units
CORNER_FILES = {-1: "ss", 0: "tt", 1: "ff"}


class ProcessMissing(RuntimeError):
    pass


class Process:
    """Generic BSIM3 cards, included with this project."""

    key = "generic180"
    title = "Generic 180 nm"
    note = "Generic 180 nm BSIM3 models, not a foundry kit: good for learning the trade-offs, not for tape-out."

    def available(self) -> bool:
        return True

    def a_vt(self, kind: str) -> float:
        """Pelgrom coefficient: sigma of a pair's threshold difference times sqrt(W L), in V m."""
        return 4e-9

    def reference(self, d) -> tuple[str, int]:
        """Model name and number of parallel units for a device."""
        return d.kind, 1

    def models(self, corner, devices) -> str:
        return (f".param dvtn={corner.dvtn:g} dvtp={corner.dvtp:g} kun={corner.kun:g} kup={corner.kup:g}\n"
                + GENERIC.read_text().strip())


class Sky130(Process):
    key = "sky130"
    title = "SkyWater SKY130"
    note = ("SkyWater's open SKY130 transistor models, before layout. Wiring is left out, and "
            "resistors and capacitors use generic tolerances, so this is not a tape-out check.")

    def available(self) -> bool:
        return cache_file().is_file()

    def a_vt(self, kind: str) -> float:
        return _sky130()["a_vt"][kind]

    def reference(self, d) -> tuple[str, int]:
        units = math.ceil(d.w / MAX_WIDTH)
        w, l = d.w / units * (1 + 1e-9), d.l * (1 + 1e-9)  # keep rounding off the bin edges
        for b in _sky130()["corners"]["tt"][d.kind]:
            if b["lmin"] <= l < b["lmax"] and b["wmin"] <= w < b["wmax"]:
                return b["name"], units
        raise ValueError(f"SKY130 has no {d.kind} model for W={d.w:g} L={d.l:g}")

    def models(self, corner, devices) -> str:
        used = {self.reference(d)[0] for d in devices}
        bins = _sky130()["corners"][CORNER_FILES[corner.speed]]
        cards = [b["card"] for kind in ("nch", "pch") for b in bins[kind] if b["name"] in used]
        return "* SkyWater SKY130 PDK models, Apache-2.0, converted to plain numbers\n" + "\n".join(cards)


PROCESSES = {p.key: p for p in (Process(), Sky130())}


# ---------------------------------------------------------------- SKY130 conversion


def cache_file() -> Path:
    root = os.environ.get("CIRCUIT_SIZER_CACHE") or Path.home() / ".cache" / "circuit-sizer"
    return Path(root) / "sky130.json"


@lru_cache(maxsize=1)
def _sky130() -> dict:
    if not cache_file().is_file():
        raise ProcessMissing("SKY130 models are not installed. Run: circuit-sizer get-sky130")
    return json.loads(cache_file().read_text())


def drop_mismatch(expression: str) -> str:
    """Remove each `+mc_mm_switch*...` term; its factors may hold nested brackets."""
    while (start := expression.find("+mc_mm_switch")) >= 0:
        depth, end = 0, start + 1
        while end < len(expression) and (depth or expression[end] not in "+-"):
            depth += {"(": 1, ")": -1}.get(expression[end], 0)
            end += 1
        expression = expression[:start] + expression[end:]
    return expression


def read_params(text: str) -> dict[str, float]:
    """`+ name = number` lines."""
    out = {}
    for name, value in re.findall(r"(\w+)\s*=\s*([^\s=]+)", re.sub(r"^\*.*$", "", text, flags=re.MULTILINE)):
        try:
            out[name.lower()] = float(value)
        except ValueError:
            continue
    return out


def resolve(expression: str, params: dict[str, float]) -> float:
    """Value of `{number+name+...}` with the mismatch terms at zero."""
    body = drop_mismatch(re.sub(r"\s", "", expression.strip("{}' ").lower()))
    total = 0.0
    for sign, term in re.findall(r"([+-]?)\s*((?:\d*\.?\d+(?:e[+-]?\d+)?|[a-z_]\w*)(?:\s*\*\s*[\w.]+)?)", body):
        value = 1.0
        for factor in term.split("*"):
            factor = factor.strip()
            value *= params[factor] if factor in params else float(factor)
        total += -value if sign == "-" else value
    return total


def convert(models: str, params: dict[str, float], device: str, kind: str) -> list[dict]:
    """The bins of one subcircuit as stand-alone numeric model cards."""
    block = re.search(rf"^\.subckt\s+{device}\s.*?^\.ends", models, re.MULTILINE | re.DOTALL).group(0)
    bins = []
    for part in re.split(r"^\.model\s+", block, flags=re.MULTILINE)[1:]:
        head, _, body = part.partition("\n")
        number = head.split()[0].rsplit(".", 1)[1]
        body = re.sub(r"^\*.*$", "", body, flags=re.MULTILINE)
        # a value may hold spaces inside braces, so match those first
        pairs = re.findall(r"(\w+)\s*=\s*(\{[^}]*\}|[^\s=]+)", body)
        values = {name.lower(): resolve(value, params) for name, value in pairs}
        name = f"{kind}_{number}"
        flat = [f"{k}={v!r}" for k, v in values.items()]
        lines = [" ".join(flat[i:i + 8]) for i in range(0, len(flat), 8)]
        card = f".model {name} {'nmos' if kind == 'nch' else 'pmos'}\n+ " + "\n+ ".join(lines)
        bins.append({"name": name, "card": card, **{k: values[k] for k in ("lmin", "lmax", "wmin", "wmax")}})
    return bins


def install_sky130() -> Path:
    """Download, check, convert, and cache."""
    with tempfile.TemporaryDirectory() as tmp:
        done = subprocess.run([sys.executable, "-m", "pip", "download", "--no-deps", "--quiet",
                               "--disable-pip-version-check", "-d", tmp, WHEEL], check=False)
        if done.returncode:
            raise ProcessMissing("The SKY130 download failed. Nothing was installed.")
        wheel = next(Path(tmp).glob("*.whl"))
        if hashlib.sha256(wheel.read_bytes()).hexdigest() != WHEEL_SHA256:
            raise ProcessMissing("The downloaded SKY130 wheel is not the expected file. Nothing was installed.")
        with zipfile.ZipFile(wheel) as z:
            def read(name: str) -> str:
                return z.read(f"sky130/src/sky130_fd_pr/{name}").decode()

            stress = read_params(read("models/parameters/lod.spice"))
            data = {"a_vt": {}, "corners": {c: {} for c in CORNER_FILES.values()}}
            for kind, part in (("nch", "nfet_01v8"), ("pch", "pfet_01v8")):
                device = f"sky130_fd_pr__{part}"
                spread = read_params(read(f"cells/{part}/{device}__mismatch.corner.spice"))
                # the file gives sigma for one device in V um; a pair differs by sqrt(2) more
                data["a_vt"][kind] = math.sqrt(2) * spread[f"{device}__vth0_slope"] * 1e-6
                for corner in CORNER_FILES.values():
                    params = stress | read_params(read(f"cells/{part}/{device}__{corner}.corner.spice"))
                    models = read(f"cells/{part}/{device}__{corner}.pm3.spice")
                    data["corners"][corner][kind] = convert(models, params, device, kind)
    path = cache_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    _sky130.cache_clear()
    return path

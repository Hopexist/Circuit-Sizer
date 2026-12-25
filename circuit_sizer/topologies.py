"""Amplifier descriptions: design variables, device sizes, netlist, hand calculation.

Node names shared by every topology: vdd, inp, inn, out, 0.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

GRID = 10e-9
LMIN = 0.18e-6
WMIN = 0.42e-6
CAP_DENSITY = 1e-15 / 1e-12  # MIM capacitor, 1 fF per square micron


def snap(x: float) -> float:
    return round(round(x / GRID) * GRID, 9)


@dataclass(frozen=True)
class Var:
    name: str
    lo: float
    hi: float
    unit: str


@dataclass(frozen=True)
class Device:
    name: str
    kind: str  # nch | pch
    d: str
    g: str
    s: str
    w: float
    l: float
    role: str
    dvth: float = 0.0  # random threshold shift, V
    dmu: float = 0.0  # random relative change in mobility

    def card(self, model: str, units: int = 1) -> str:
        bulk = "0" if self.kind == "nch" else "vdd"
        # 0.5 um source/drain extension sets junction area and perimeter
        w = self.w / units
        a, p = w * 0.5e-6, 2 * (w + 0.5e-6)
        many = f" m={units}" if units > 1 else ""
        mismatch = f" delvto={self.dvth:.5g} mulu0={1 + self.dmu:.6g}" if self.dvth or self.dmu else ""
        return (
            f"{self.name} {self.d} {self.g} {self.s} {bulk} {model} "
            f"w={w:.4g} l={self.l:.4g} ad={a:.4g} as={a:.4g} pd={p:.4g} ps={p:.4g}{many}{mismatch}"
        )


@dataclass(frozen=True)
class Circuit:
    devices: tuple[Device, ...]
    passives: tuple[tuple[str, str, str, float], ...]  # name, node, node, value
    ibias: float  # drawn from vdd into node "bias"

    def cards(self, reference: Callable, res: float = 1.0, cap: float = 1.0) -> str:
        """Netlist lines. reference(device) gives its model and unit count; res and cap scale on-chip passives for process corners."""
        lines = [d.card(*reference(d)) for d in self.devices]
        lines += [f"{n} {a} {b} {v * (res if n[0] == 'R' else cap):.6g}"
                  for n, a, b, v in self.passives]
        lines.append(f"Ibias vdd bias {self.ibias:.6g}")
        return "\n".join(lines)

    @property
    def tail(self) -> str:
        """The device that biases the input pair."""
        return next(d.name for d in self.devices if "tail" in (d.d, d.s) and d.role == "Tail source").lower()

    @property
    def area(self) -> float:
        gates = sum(d.w * d.l for d in self.devices)
        caps = sum(v for n, _, _, v in self.passives if n[0] == "C")
        return gates + caps / CAP_DENSITY


@dataclass(frozen=True)
class Topology:
    key: str
    title: str
    variables: tuple[Var, ...]
    build: Callable[[dict], Circuit]
    hand: Callable[[object], dict]
    slew_guess: Callable[[dict, float], float]  # sizes, load -> V/s; only sets the transient time scale
    defaults: dict  # spec targets
    cl: float

    def clip(self, sizes: dict) -> dict:
        return {v.name: min(max(sizes[v.name], v.lo), v.hi) for v in self.variables}


# Rough process numbers, used only to seed the search.
KN, KP = 280e-6, 70e-6  # uCox, A/V^2


def _wl(k: float, i: float, vov: float) -> float:
    """W/L for drain current i at overdrive vov, square law."""
    return 2 * i / (k * vov**2)


# ---------------------------------------------------------------- five-transistor OTA


def _build_ota(x: dict) -> Circuit:
    w1, l1, w3, l3, w5, l5 = (snap(x[k]) for k in ("W1", "L1", "W3", "L3", "W5", "L5"))
    w8 = snap(max(w5 / 2, WMIN))
    return Circuit(
        devices=(
            Device("M1", "nch", "x", "inp", "tail", w1, l1, "Input pair"),
            Device("M2", "nch", "out", "inn", "tail", w1, l1, "Input pair"),
            Device("M3", "pch", "x", "x", "vdd", w3, l3, "Mirror load"),
            Device("M4", "pch", "out", "x", "vdd", w3, l3, "Mirror load"),
            Device("M5", "nch", "tail", "bias", "0", w5, l5, "Tail source"),
            Device("M8", "nch", "bias", "bias", "0", w8, l5, "Bias diode"),
        ),
        passives=(),
        ibias=x["Ibias"],
    )


def _hand_ota(p) -> dict:
    gm = 2 * math.pi * p.target("gbw_hz", 50e6) * p.cl * 1.1
    itail = max(gm * 0.15, p.target("slew_v_s", 1e6) * p.cl)
    length = 0.5e-6
    return {
        "W1": _wl(KN, itail / 2, 0.15) * length, "L1": length,
        "W3": _wl(KP, itail / 2, 0.2) * length, "L3": length,
        "W5": _wl(KN, itail, 0.2) * length, "L5": length,
        "Ibias": itail / 2,
    }


# ---------------------------------------------------------------- two-stage Miller


def _build_miller(x: dict) -> Circuit:
    w1, l1, w3, l3, w5, l5 = (snap(x[k]) for k in ("W1", "L1", "W3", "L3", "W5", "L5"))
    w8 = snap(max(w5 / 2, WMIN))
    w7 = snap(w5 * x["K7"])
    # Equal gate drive on M3/M4/M6 cancels the systematic offset.
    w6 = snap(2 * w3 * w7 / w5)
    return Circuit(
        devices=(
            Device("M1", "nch", "x", "inn", "tail", w1, l1, "Input pair"),
            Device("M2", "nch", "y", "inp", "tail", w1, l1, "Input pair"),
            Device("M3", "pch", "x", "x", "vdd", w3, l3, "Mirror load"),
            Device("M4", "pch", "y", "x", "vdd", w3, l3, "Mirror load"),
            Device("M5", "nch", "tail", "bias", "0", w5, l5, "Tail source"),
            Device("M6", "pch", "out", "y", "vdd", w6, l3, "Output driver"),
            Device("M7", "nch", "out", "bias", "0", w7, l5, "Output sink"),
            Device("M8", "nch", "bias", "bias", "0", w8, l5, "Bias diode"),
        ),
        passives=(("Cc", "z", "out", x["Cc"]), ("Rz", "y", "z", x["Rz"])),
        ibias=x["Ibias"],
    )


def _hand_miller(p) -> dict:
    """Allen & Holberg style: Cc from the load, gm1 from GBW, gm6 = 10 gm1."""
    cc = max(0.3 * p.cl, 0.2e-12)
    gm1 = 2 * math.pi * p.target("gbw_hz", 20e6) * cc
    itail = max(gm1 * 0.15, p.target("slew_v_s", 1e6) * cc)
    gm6 = 10 * gm1
    i7 = max(gm6 * 0.2 / 2, itail)
    length = 0.5e-6
    return {
        "W1": _wl(KN, itail / 2, 0.15) * length, "L1": length,
        "W3": _wl(KP, itail / 2, 0.2) * length, "L3": length,
        "W5": _wl(KN, itail, 0.2) * length, "L5": length,
        "K7": i7 / itail,
        "Ibias": itail / 2, "Cc": cc, "Rz": 1 / gm6,
    }


# ---------------------------------------------------------------- folded cascode


def _build_folded(x: dict) -> Circuit:
    w1, l1, w3, l3, w5, l5 = (snap(x[k]) for k in ("W1", "L1", "W3", "L3", "W5", "L5"))
    w6, w8, lc, w10, l10 = (snap(x[k]) for k in ("W6", "W8", "Lc", "W10", "L10"))
    # The reference branch runs at Ibias, the tail at four times that. K6 is the cascode
    # current over the input-device current, so M3 and M4 carry 2 Ibias (1 + K6).
    ref = snap(max(w5 / 4, WMIN))
    wp = snap(max(w3 / (2 * (1 + x["K6"])), WMIN))
    # Diodes at Dn (Dp) times the cascode's current density leave the devices behind it headroom.
    wn_bias = snap(max(w8 / (2 * x["K6"] * x["Dn"]), WMIN))
    wp_bias = snap(max(w6 / (2 * x["K6"] * x["Dp"]), WMIN))
    return Circuit(
        devices=(
            Device("M1", "nch", "fa", "inp", "tail", w1, l1, "Input pair"),
            Device("M2", "nch", "fb", "inn", "tail", w1, l1, "Input pair"),
            Device("M3", "pch", "fa", "vbp", "vdd", w3, l3, "Folding source"),
            Device("M4", "pch", "fb", "vbp", "vdd", w3, l3, "Folding source"),
            Device("M5", "nch", "tail", "bias", "0", w5, l5, "Tail source"),
            Device("M6", "pch", "x", "vcp", "fa", w6, lc, "P cascode"),
            Device("M7", "pch", "out", "vcp", "fb", w6, lc, "P cascode"),
            Device("M8", "nch", "x", "vcn", "ma", w8, lc, "N cascode"),
            Device("M9", "nch", "out", "vcn", "mb", w8, lc, "N cascode"),
            Device("M10", "nch", "ma", "x", "0", w10, l10, "Mirror load"),
            Device("M11", "nch", "mb", "x", "0", w10, l10, "Mirror load"),
            Device("M12", "nch", "bias", "bias", "0", ref, l5, "Bias diode"),
            Device("M13", "nch", "vbp", "bias", "0", ref, l5, "Bias source"),
            Device("M14", "pch", "vbp", "vbp", "vdd", wp, l3, "Bias diode"),
            Device("M15", "nch", "vcn", "vcn", "0", wn_bias, lc, "Cascode bias"),
            Device("M16", "pch", "vcn", "vbp", "vdd", wp, l3, "Bias source"),
            Device("M17", "pch", "vcp", "vcp", "vdd", wp_bias, lc, "Cascode bias"),
            Device("M18", "nch", "vcp", "bias", "0", ref, l5, "Bias source"),
        ),
        passives=(),
        ibias=x["Ibias"],
    )


def _hand_folded(p) -> dict:
    gm = 2 * math.pi * p.target("gbw_hz", 50e6) * p.cl * 1.2
    itail = max(gm * 0.15, p.target("slew_v_s", 1e6) * p.cl)
    side, k6 = itail / 2, 1.2
    length = 0.4e-6
    return {
        "W1": _wl(KN, side, 0.15) * length, "L1": length,
        "W3": _wl(KP, side * (1 + k6), 0.2) * length, "L3": length,
        "W5": _wl(KN, itail, 0.2) * length, "L5": length,
        "W6": _wl(KP, side * k6, 0.2) * length, "W8": _wl(KN, side * k6, 0.15) * length, "Lc": length,
        "W10": _wl(KN, side * k6, 0.2) * length, "L10": length,
        "K6": k6, "Dn": 6, "Dp": 6, "Ibias": itail / 4,
    }


_COMMON = (
    Var("W1", WMIN, 200e-6, "m"), Var("L1", LMIN, 2e-6, "m"),
    Var("W3", WMIN, 100e-6, "m"), Var("L3", LMIN, 2e-6, "m"),
    Var("W5", 2 * WMIN, 100e-6, "m"), Var("L5", LMIN, 2e-6, "m"),
)

TOPOLOGIES = {
    "miller": Topology(
        key="miller",
        title="Two-stage Miller op-amp",
        variables=_COMMON + (
            Var("K7", 0.5, 20, ""), Var("Ibias", 0.5e-6, 200e-6, "A"),
            Var("Cc", 0.2e-12, 10e-12, "F"), Var("Rz", 50, 20e3, "ohm"),
        ),
        build=_build_miller,
        hand=_hand_miller,
        slew_guess=lambda x, cl: 2 * x["Ibias"] * min(1 / x["Cc"], x["K7"] / (cl + x["Cc"])),
        defaults={"gain_db": 70, "gbw_hz": 20e6, "pm_deg": 60, "slew_v_s": 10e6},
        cl=2e-12,
    ),
    "ota": Topology(
        key="ota",
        title="Five-transistor OTA",
        variables=_COMMON + (Var("Ibias", 0.5e-6, 500e-6, "A"),),
        build=_build_ota,
        hand=_hand_ota,
        slew_guess=lambda x, cl: 2 * x["Ibias"] / cl,
        defaults={"gain_db": 40, "gbw_hz": 50e6, "pm_deg": 60, "slew_v_s": 20e6},
        cl=1e-12,
    ),
    "folded": Topology(
        key="folded",
        title="Folded-cascode OTA",
        variables=_COMMON + (
            Var("W6", WMIN, 200e-6, "m"), Var("W8", WMIN, 100e-6, "m"), Var("Lc", LMIN, 1e-6, "m"),
            Var("W10", WMIN, 100e-6, "m"), Var("L10", LMIN, 2e-6, "m"),
            Var("K6", 0.6, 4, ""), Var("Dn", 2, 30, ""), Var("Dp", 2, 30, ""),
            Var("Ibias", 0.25e-6, 250e-6, "A"),
        ),
        build=_build_folded,
        hand=_hand_folded,
        # the output can source no more than M4 delivers and sink no more than the mirror asks
        slew_guess=lambda x, cl: 4 * x["Ibias"] * min(1, x["K6"]) / cl,
        defaults={"gain_db": 70, "gbw_hz": 50e6, "pm_deg": 60, "slew_v_s": 20e6},
        cl=1e-12,
    ),
}

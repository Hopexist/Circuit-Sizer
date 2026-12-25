"""Run ngspice in batch mode and turn its output into metrics."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .process import PROCESSES
from .topologies import Circuit, Topology

TIMEOUT = 20.0


class NgspiceMissing(RuntimeError):
    pass


@dataclass(frozen=True)
class Corner:
    name: str
    dvtn: float = 0.0
    dvtp: float = 0.0
    kun: float = 1.0
    kup: float = 1.0
    res: float = 1.0
    cap: float = 1.0
    vdd_scale: float = 1.0
    temp: float = 27.0
    speed: int = 0  # which corner file a foundry process uses


def _corner(name, speed, vdd_scale, temp):
    """speed: +1 fast, -1 slow. Moves both device types, and on-chip R (15%) and C (10%)."""
    dv, ku = -0.03 * speed, 1 + 0.08 * speed
    return Corner(name, dv, dv, ku, ku, 1 - 0.15 * speed, 1 - 0.10 * speed, vdd_scale, temp, speed)


NOMINAL = Corner("Typical, 27 °C")
CORNERS = (
    NOMINAL,
    _corner("Slow, 125 °C, low supply", -1, 0.9, 125.0),
    _corner("Slow, −40 °C, low supply", -1, 0.9, -40.0),
    _corner("Fast, 125 °C, high supply", +1, 1.1, 125.0),
    _corner("Fast, −40 °C, high supply", +1, 1.1, -40.0),
)

_MARK = "@@deck "
_PRINT = re.compile(r"^\s*([@\w\[\]#().]+)\s*=\s*([-+\d.eE]+)\s*$", re.MULTILINE)


def _header(circuit: Circuit, corner: Corner, vdd: float, cl: float, process: str) -> str:
    models = PROCESSES[process]
    supply = vdd * corner.vdd_scale
    return f"""* circuit-sizer
{models.models(corner, circuit.devices)}
.temp {corner.temp:g}
Vdd vdd 0 {supply:g}
{circuit.cards(models.reference, corner.res, corner.cap)}
CL out 0 {cl:g}
"""


STEP = 0.4  # V, follower test step
RANGE_ERROR = 0.01  # V, how far a follower may stray before its input range ends
# Same open-loop bench, but the 1 V AC drive moves to both inputs, then to the supply.
REJECTION_ANALYSIS = """alter @vcm[acmag]=1
ac dec 10 10 1g
wrdata common.txt v(out)
alter @vcm[acmag]=0
alter @vin[acmag]=0
alter @vdd[acmag]=1
ac dec 10 10 1g
wrdata supply.txt v(out)
alter @vdd[acmag]=0
alter @vin[acmag]=1
"""
RANGE_CURRENT = 0.1  # and how much of its mid-supply value the tail current may lose or gain
RANGE_ANALYSIS = """save all @{tail}[id]
dc vin 0 {supply:g} {step:g}
wrdata range.txt v(out) @{tail}[id]
"""
# Run as a follower, whose gain is one, so output noise is also input noise.
NOISE_ANALYSIS = """noise v(out) vin dec 10 1 10g
print onoise_total
setplot previous
wrdata noise.txt inoise_spectrum
"""


def step_window(topology: Topology, sizes: dict, cl: float) -> float:
    """Seconds allowed per edge: about twice the expected slewing plus settling time."""
    return 4 * STEP / topology.slew_guess(sizes, cl)


def netlist(circuit: Circuit, corner: Corner, vdd: float, cl: float, window: float,
            extras: tuple[str, ...] = (), points: int = 60, process: str = "generic180") -> str:
    """Bias point, open-loop AC, a follower step, then any extras, all on one circuit.

    For AC a huge L closes the loop at DC only and a huge C grounds inn. For the step
    both shrink to nothing, which wires the amplifier as a unity-gain follower.
    """
    saves = " ".join(
        f"@{d.name.lower()}[{q}]" for d in circuit.devices for q in ("id", "gm", "vds", "vdsat")
    )
    supply = vdd * corner.vdd_scale
    mid = supply / 2
    delay, edge = window * 0.05, window / 1000
    return f"""{_header(circuit, corner, vdd, cl, process)}\
Vin inp 0 dc {mid:g} ac 1 pulse({mid - STEP / 2:g} {mid + STEP / 2:g} {delay:g} {edge:g} {edge:g} {window:g} 1)
Lfb out inn 1e9
Cfb inn cm 1e9
Vcm cm 0 dc 0 ac 0
.control
set numdgt=7
op
print {saves} i(vdd) v(out)
ac dec 20 10 10g
wrdata ac.txt v(out)
{REJECTION_ANALYSIS if "rejection" in extras else ""}alter lfb=1e-15
alter cfb=1e-21
tran {window / points:g} {delay + 2 * window:g}
linearize v(inp) v(out)
wrdata step.txt v(inp) v(out)
{NOISE_ANALYSIS if "noise" in extras else ""}\
{RANGE_ANALYSIS.format(supply=supply, step=supply / 180, tail=circuit.tail) if "range" in extras else ""}.endc
.end
"""


def _run_decks(netlists: list[str]) -> tuple[list, bool]:
    """Several decks in one ngspice process. Returns (results, finished cleanly)."""
    exe = shutil.which("ngspice")
    if exe is None:
        raise NgspiceMissing("ngspice is not on PATH. Run ./scripts/setup.sh to install it.")
    clean = True
    with tempfile.TemporaryDirectory(prefix="sizer-") as tmp:
        # spinit asks for 8 OpenMP threads, which fight each other across workers
        script = ["* driver", "R1 a 0 1", ".control", "set num_threads=1"]
        for i, text in enumerate(netlists):
            Path(tmp, f"{i}.sp").write_text(
                re.sub(r"^wrdata (\w+)", rf"wrdata {i}-\1", text, flags=re.MULTILINE))
            script += [f"echo {_MARK}{i}", f"source {i}.sp", "remcirc", "destroy all"]
        script += [f"echo {_MARK}end", ".endc", ".end", ""]
        Path(tmp, "driver.sp").write_text("\n".join(script))
        try:
            stdout = subprocess.run(
                [exe, "-b", "-n", "driver.sp"], check=False, cwd=tmp, timeout=TIMEOUT,
                env={**os.environ, "OMP_NUM_THREADS": "1", "OMP_WAIT_POLICY": "passive"},
                capture_output=True, text=True, errors="replace",
            ).stdout
        except subprocess.TimeoutExpired as err:
            stdout = (err.stdout or b"").decode(errors="replace")
        logs = {}
        for part in stdout.split(_MARK)[1:]:
            label, _, body = part.partition("\n")
            logs[label.strip()] = body
        clean = "end" in logs
        results = []
        for i, text in enumerate(netlists):
            try:
                tables = {kind: np.loadtxt(Path(tmp, f"{i}-{kind}.txt"), ndmin=2)
                          for kind in re.findall(r"^wrdata (\w+)", text, re.MULTILINE)}
                ok = all(t.shape[0] >= 10 and np.isfinite(t).all() for t in tables.values())
                results.append((logs[str(i)], tables) if ok else None)
            except (OSError, ValueError, KeyError):
                results.append(None)
    return results, clean


def run_ngspice(netlists: list[str]) -> list[tuple[str, dict[str, np.ndarray]] | None]:
    """(log, {analysis: table}) per deck, or None where the simulation failed.

    Starting ngspice costs more than simulating one amplifier, so decks share a process.
    If one deck takes the process down, the others are re-run alone.
    """
    results, clean = _run_decks(netlists)
    if not clean and len(netlists) > 1:
        results = [_run_decks([n])[0][0] for n in netlists]
    return results


def ac_metrics(freq: np.ndarray, h: np.ndarray) -> dict | None:
    """Gain, bandwidth and phase margin from a complex open-loop response."""
    mag = 20 * np.log10(np.maximum(np.abs(h), 1e-12))
    phase = np.degrees(np.unwrap(np.angle(h)))
    # The response starts non-inverting; anything else is a mis-biased circuit.
    if abs(phase[0]) > 45 or mag[0] <= 0:
        return None
    below = np.nonzero(mag < 0)[0]
    if below.size == 0:
        return None
    logf = np.log10(freq)

    def crossing(level: float) -> float:
        i = int(np.nonzero(mag < level)[0][0])
        t = (mag[i - 1] - level) / (mag[i - 1] - mag[i])
        return logf[i - 1] + t * (logf[i] - logf[i - 1])

    lu = crossing(0.0)
    return {
        "gain_db": float(mag[0]),
        "bw_hz": float(10 ** crossing(mag[0] - 3.0103)),
        "gbw_hz": float(10**lu),
        "pm_deg": float(180 + np.interp(lu, logf, phase)),
        "freq": freq, "mag_db": mag, "phase_deg": phase,
    }


def rejection_db(freq: np.ndarray, gain_db: np.ndarray, table: np.ndarray) -> np.ndarray:
    """Differential gain over an unwanted gain, at the unwanted sweep's frequencies."""
    unwanted = 20 * np.log10(np.maximum(np.hypot(table[:, 1], table[:, 2]), 1e-12))
    return np.interp(np.log10(table[:, 0]), np.log10(freq), gain_db) - unwanted


def input_range(vin: np.ndarray, vout: np.ndarray, tail: np.ndarray) -> tuple[float, float]:
    """Input span around mid-supply where a follower tracks and the input pair keeps its bias.

    Tracking alone is not enough: a starved amplifier still settles to the right voltage.
    """
    mid = len(vin) // 2
    good = np.abs(vout - vin) <= RANGE_ERROR
    good &= np.abs(tail / tail[mid] - 1) <= RANGE_CURRENT
    if not good[mid]:
        return float(vin[mid]), float(vin[mid])
    bad_below, bad_above = np.nonzero(~good[:mid])[0], np.nonzero(~good[mid:])[0]
    lo = bad_below[-1] + 1 if bad_below.size else 0
    hi = mid + bad_above[0] - 1 if bad_above.size else len(vin) - 1
    return float(vin[lo]), float(vin[hi])


def simulate_many(topology: Topology, jobs: list[tuple[dict, Corner]], cl: float,
                  vdd: float, extras: tuple[str, ...] = (),
                  process: str = "generic180") -> list[dict | None]:
    """All metrics for each (sizes, corner)."""
    return simulate_circuits(
        [(topology.build(sizes), corner, step_window(topology, sizes, cl)) for sizes, corner in jobs],
        cl, vdd, extras, process)


def simulate_circuits(jobs: list[tuple[Circuit, Corner, float]], cl: float, vdd: float,
                      extras: tuple[str, ...] = (), process: str = "generic180") -> list[dict | None]:
    """All metrics for each (circuit, corner, step window)."""
    decks = [netlist(circuit, corner, vdd, cl, window, extras, process=process) for circuit, corner, window in jobs]
    return [
        result and _metrics(circuit, vdd * corner.vdd_scale, window, *result)
        for (circuit, corner, window), result in zip(jobs, run_ngspice(decks))
    ]


def simulate(topology: Topology, sizes: dict, cl: float, vdd: float,
             corner: Corner = NOMINAL, extras: tuple[str, ...] = (),
             process: str = "generic180") -> dict | None:
    """One design at one corner. None if the circuit does not bias up."""
    return simulate_many(topology, [(sizes, corner)], cl, vdd, extras, process)[0]


def _metrics(circuit: Circuit, supply: float, window: float, text: str,
             tables: dict[str, np.ndarray]) -> dict | None:
    values = {k.lower(): float(v) for k, v in _PRINT.findall(text)}
    ac, step = tables["ac"], tables["step"]
    metrics = ac_metrics(ac[:, 0], ac[:, 1] + 1j * ac[:, 2])
    if metrics is None:
        return None
    try:
        op = {
            d.name: {q: abs(values[f"@{d.name.lower()}[{q}]"])
                     for q in ("id", "gm", "vds", "vdsat")}
            for d in circuit.devices
        }
        supply_current = abs(values["i(vdd)"])
        if "common" in tables:
            args = metrics["freq"], metrics["mag_db"]
            cmrr, psrr = (rejection_db(*args, tables[k]) for k in ("common", "supply"))
            metrics.update(cmrr_db=float(cmrr[0]), psrr_db=float(psrr[0]), cmrr_curve=cmrr,
                           psrr_curve=psrr, rejection_freq=tables["common"][:, 0])
        if "range" in tables:
            lo, hi = input_range(*tables["range"][:, [0, 1, 3]].T)
            metrics.update(range_v=hi - lo, range_lo_v=lo, range_hi_v=hi)
        if "noise" in tables:
            metrics["noise_v"] = values["onoise_total"]
            metrics["noise_freq"], metrics["noise_density"] = tables["noise"].T
    except KeyError:
        return None
    edges = step_metrics(step[:, 0], step[:, 1], step[:, 3], window)
    if edges is None:
        return None
    metrics.update(
        offset_v=values["v(out)"] - supply / 2,
        power_w=supply_current * supply,
        area_m2=circuit.area,
        slew_v_s=min(edges["slew_rise_v_s"], edges["slew_fall_v_s"]),
        step=edges,
        sat_margin_v=min(o["vds"] - o["vdsat"] for o in op.values()),
        op=op,
    )
    return metrics


def _edge(t: np.ndarray, y: np.ndarray, v0: float, v1: float) -> tuple[float, float, float]:
    """Slew (20% to 80%), overshoot and 1% settling time of one edge starting at t[0].

    An edge that never arrives gets the average slope it did manage.
    """
    rel = (y - v0) / (v1 - v0)
    size = abs(v1 - v0)
    if rel.max() < 0.8:
        return max(rel.max(), 1e-6) * size / (t[-1] - t[0]), 0.0, float(t[-1] - t[0])

    def at(level):
        i = max(int(np.argmax(rel >= level)), 1)
        return t[i - 1] + (t[i] - t[i - 1]) * (level - rel[i - 1]) / (rel[i] - rel[i - 1])

    late = np.nonzero(np.abs(rel - rel[-1]) > 0.01)[0]
    settle = t[min(late[-1] + 1, len(t) - 1)] - t[0] if late.size else 0.0
    return 0.6 * size / (at(0.8) - at(0.2)), max(0.0, rel.max() - 1), float(settle)


def step_metrics(t: np.ndarray, vin: np.ndarray, vout: np.ndarray, window: float) -> dict | None:
    delay = window * 0.05
    rise = (t >= delay) & (t < delay + window)
    fall = t >= delay + window
    lo, hi = vin.min(), vin.max()
    # A follower that is not near its input before the step is not following.
    if abs(vout[0] - lo) > 0.1:
        return None
    up = _edge(t[rise], vout[rise], lo, hi)
    down = _edge(t[fall], vout[fall], float(vout[rise][-1]), lo)
    return {
        "t": t, "vin": vin, "vout": vout,
        "slew_rise_v_s": float(up[0]), "slew_fall_v_s": float(down[0]),
        "overshoot": float(max(up[1], down[1])), "settle_s": max(up[2], down[2]),
    }

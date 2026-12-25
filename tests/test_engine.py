"""Engine tests. They run real ngspice: a mocked simulator would prove nothing here."""

import json
import math

import numpy as np
import pytest

from circuit_sizer.cli import eng, main
from circuit_sizer.optimizer import Sizer, sweep
from circuit_sizer.simulator import (
    CORNERS,
    NOMINAL,
    ac_metrics,
    netlist,
    run_ngspice,
    simulate,
    simulate_many,
    step_metrics,
    step_window,
)
from circuit_sizer.spec import SAT_MARGIN, Problem, Spec
from circuit_sizer.topologies import TOPOLOGIES


def default_problem(key, **changes):
    top = TOPOLOGIES[key]
    targets = {**top.defaults, **changes}
    return Problem(key, tuple(Spec(k, v) for k, v in targets.items()), cl=top.cl)


def hand_sizes(key):
    top = TOPOLOGIES[key]
    return top.clip(top.hand(default_problem(key)))


# ---- metric extraction against a response with a known answer


def test_ac_metrics_match_two_pole_theory():
    f = np.logspace(1, 10, 181)
    a0, p1, p2 = 1000.0, 1e4, 3e7
    m = ac_metrics(f, a0 / ((1 + 1j * f / p1) * (1 + 1j * f / p2)))
    # exact crossing: (1+(f/p1)^2)(1+(f/p2)^2) = a0^2
    a, b, c = 1 / (p1 * p2) ** 2, 1 / p1**2 + 1 / p2**2, 1 - a0**2
    fu = math.sqrt((-b + math.sqrt(b * b - 4 * a * c)) / (2 * a))
    pm = 180 - math.degrees(math.atan(fu / p1) + math.atan(fu / p2))
    assert m["gain_db"] == pytest.approx(60, abs=0.01)
    assert m["bw_hz"] == pytest.approx(p1, rel=0.01)
    assert m["gbw_hz"] == pytest.approx(fu, rel=0.01)
    assert m["pm_deg"] == pytest.approx(pm, abs=0.5)


def test_ac_metrics_reject_inverted_or_gainless_response():
    f = np.logspace(1, 10, 181)
    assert ac_metrics(f, -100 / (1 + 1j * f / 1e4)) is None
    assert ac_metrics(f, 0.5 / (1 + 1j * f / 1e4)) is None


# ---- cost


def test_cost_puts_any_pass_ahead_of_any_miss():
    p = Problem("ota", (Spec("gain_db", 40),))
    base = {"gain_db": 40, "power_w": 1e-2, "area_m2": 1e-10, "sat_margin_v": SAT_MARGIN}
    near_miss = {**base, "gain_db": 39.999, "power_w": 2e-3}
    assert p.feasible(base) and not p.feasible(near_miss)
    assert p.cost(base) < p.cost(near_miss) < p.cost(None)


@pytest.mark.parametrize("bad", [0, -1, math.nan, math.inf])
def test_spec_rejects_bad_targets(bad):
    with pytest.raises(ValueError):
        Spec("gain_db", bad)


# ---- simulator


@pytest.mark.parametrize("key", TOPOLOGIES)
def test_open_loop_physics(key):
    """Second opinions on what ngspice reports, from first principles."""
    top, x, cl = TOPOLOGIES[key], hand_sizes(key), TOPOLOGIES[key].cl
    m = simulate(top, x, cl, 1.8)
    assert m["op"]["M1"]["id"] == pytest.approx(m["op"]["M5"]["id"] / 2, rel=0.05)
    supply = x["Ibias"] + m["op"]["M5"]["id"] + (m["op"]["M7"]["id"] if key == "miller" else 0)
    assert m["power_w"] == pytest.approx(1.8 * supply, rel=0.01)
    c = x.get("Cc", cl)
    assert m["gbw_hz"] == pytest.approx(m["op"]["M1"]["gm"] / (2 * math.pi * c), rel=0.35)


def test_batching_does_not_change_results():
    top, x = TOPOLOGIES["miller"], hand_sizes("miller")
    jobs = [(s, c) for s in (x, {**x, "W1": 5e-6}) for c in CORNERS]
    batch = simulate_many(top, jobs, top.cl, 1.8)
    for (s, c), m in zip(jobs, batch):
        alone = simulate(top, s, top.cl, 1.8, c)
        assert (alone["gbw_hz"], alone["power_w"]) == (m["gbw_hz"], m["power_w"])


def test_a_broken_deck_does_not_spoil_its_neighbours():
    top = TOPOLOGIES["ota"]
    x = hand_sizes("ota")
    good = netlist(top.build(x), NOMINAL, 1.8, top.cl, step_window(top, x, top.cl))
    broken = good.replace("nch", "no_such_model", 1)
    quits = good.replace("set numdgt=7", "quit 1")
    out = run_ngspice([good, broken, quits, good])
    assert [r is not None for r in out] == [True, False, False, True]


def test_step_metrics_on_a_known_ramp():
    window, rate = 1e-7, 10e6
    t = np.linspace(0, 2.05 * window, 2000)
    d = 0.05 * window
    vin = np.where((t >= d) & (t < d + window), 1.1, 0.7)
    vout = np.clip(0.7 + rate * (t - d), 0.7, 1.1)
    vout = np.where(t >= d + window, np.clip(1.1 - rate / 2 * (t - d - window), 0.7, 1.1), vout)
    m = step_metrics(t, vin, vout, window)
    assert m["slew_rise_v_s"] == pytest.approx(rate, rel=0.02)
    assert m["slew_fall_v_s"] == pytest.approx(rate / 2, rel=0.02)
    assert m["overshoot"] == pytest.approx(0, abs=0.01)


@pytest.mark.parametrize("key", TOPOLOGIES)
def test_slew_is_set_by_tail_current(key):
    top, x = TOPOLOGIES[key], hand_sizes(key)
    m = simulate(top, x, top.cl, 1.8)
    # parasitics make the real amplifier slower than I/C, never faster than a little
    assert 0.5 < m["slew_v_s"] / top.slew_guess(x, top.cl) < 1.1
    assert m["step"]["overshoot"] < 0.15


# ---- optimizer


@pytest.mark.parametrize("key", TOPOLOGIES)
def test_sizes_every_topology_at_every_corner(key):
    p = default_problem(key)
    r = Sizer(p, effort="quick").run()
    assert r["feasible"] and all(c["feasible"] for c in r["corners"])
    assert r["nominal"]["power_w"] < r["hand"]["nominal"]["power_w"]
    # re-simulate the reported sizes from scratch
    again = simulate(TOPOLOGIES[key], r["sizes"], p.cl, p.vdd)
    assert again["power_w"] == pytest.approx(r["nominal"]["power_w"], rel=1e-6)
    json.dumps(r, allow_nan=False)


def test_impossible_target_is_reported_as_missed():
    r = Sizer(default_problem("ota", gain_db=90), effort="quick", robust=False).run()
    assert r["feasible"] is False


def test_same_seed_same_answer_for_any_worker_count():
    p = default_problem("ota")
    runs = [Sizer(p, effort="quick", robust=False, seed=3, workers=w).run()["sizes"] for w in (1, 4)]
    assert runs[0] == runs[1]


def test_sweep_costs_more_power_for_more_bandwidth():
    p = default_problem("ota")
    start = Sizer(p, effort="quick", robust=False).run()["sizes"]
    points = sweep(p, start, factors=(0.5, 1, 2), robust=False)
    assert all(q["feasible"] for q in points)
    watts = [q["power_w"] for q in points]
    assert watts == sorted(watts)


# ---- cli


@pytest.mark.parametrize("value,unit,text", [
    (5.16e-5, "W", "51.6 µW"), (2e7, "Hz", "20 MHz"), (1e7, "V/s", "10 V/µs"),
    (1e-3, "W", "1 mW"), (2.64e-10, "m2", "264 µm²"),
])
def test_eng(value, unit, text):
    assert eng(value, unit) == text


def test_cli_run_and_report(tmp_path, capsys):
    out, page = tmp_path / "run.json", tmp_path / "r.html"
    assert main(["run", "ota", "--effort", "quick", "--nominal-only", "--out", str(out)]) == 0
    assert "All targets met" in capsys.readouterr().out
    assert main(["report", str(out), "-o", str(page)]) == 0
    assert '"title":"Five-transistor OTA"' in page.read_text()


def test_cli_rejects_bad_input(capsys):
    assert main(["run", "ota", "--cl", "5"]) == 2
    assert "load capacitance" in capsys.readouterr().err

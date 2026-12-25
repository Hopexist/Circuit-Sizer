"""Engine tests. They run real ngspice: a mocked simulator would prove nothing here."""

import json
import math
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from circuit_sizer.cli import eng, main
from circuit_sizer.mismatch import A_MU, A_VT, monte_carlo
from circuit_sizer.optimizer import Sizer, sweep
from circuit_sizer.sensitivity import sensitivity
from circuit_sizer.simulator import (
    CORNERS,
    NOMINAL,
    ac_metrics,
    input_range,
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
    assert p.rank(base) < p.rank(near_miss) < p.rank(None)
    # and far from the edge the search is pulled back towards meeting the target
    assert p.cost({**base, "gain_db": 20, "power_w": 2e-3}) > p.cost(base)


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
    from_supply = [d.name for d in top.build(x).devices if d.s == "vdd"]
    supply = x["Ibias"] + sum(m["op"][name]["id"] for name in from_supply)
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
    if key == "folded":
        assert m["op"]["M4"]["id"] > m["op"]["M5"]["id"]  # so the tail, not the fold, sets the limit
    # parasitics make the real amplifier slower than I/C, never faster than a little
    assert 0.5 < m["slew_v_s"] / top.slew_guess(x, top.cl) < 1.1
    assert m["step"]["overshoot"] < 0.15


# ---- noise, rejection, input range


def test_noise_matches_device_formulas():
    """White and 1/f parts against the SPICE2 equations for the four first-stage devices."""
    x, top = hand_sizes("ota"), TOPOLOGIES["ota"]
    m = simulate(top, x, top.cl, 1.8, NOMINAL, ("noise",))
    psd = lambda f: np.interp(f, m["noise_freq"], m["noise_density"]) ** 2
    flicker = (psd(1e3) - psd(1e6)) * 1e3
    white = psd(1e6) - flicker / 1e6
    gm1, gm3, i = m["op"]["M1"]["gm"], m["op"]["M3"]["gm"], m["op"]["M1"]["id"]
    thermal = 2 * (8 / 3) * 1.38e-23 * 300.15 * (gm1 + gm3) / gm1**2
    assert 1.0 < white / thermal < 1.5  # body transconductance adds to the gm-only formula
    cox = 3.9 * 8.854e-12 / 4.1e-9
    by_hand = sum(2 * kf * i / (cox * (x[ln] - 20e-9) ** 2) for kf, ln in ((2e-28, "L1"), (5e-29, "L3")))
    assert flicker == pytest.approx(by_hand / gm1**2, rel=0.15)
    # a one-pole follower integrates white noise over pi/2 times its bandwidth
    total = math.sqrt(white * math.pi / 2 * m["gbw_hz"] + flicker * math.log(m["gbw_hz"]))
    assert m["noise_v"] == pytest.approx(total, rel=0.15)


def test_rejection_matches_two_input_superposition():
    """CMRR again, from separate runs driving one input at a time."""
    x, top = hand_sizes("ota"), TOPOLOGIES["ota"]
    m = simulate(top, x, top.cl, 1.8, NOMINAL, ("rejection",))
    deck = netlist(top.build(x), NOMINAL, 1.8, top.cl, step_window(top, x, top.cl))
    only_inn = deck.replace("ac 1 pulse", "ac 0 pulse").replace("Vcm cm 0 dc 0 ac 0", "Vcm cm 0 dc 0 ac 1")
    a, b = (t[1]["ac"][0] for t in run_ngspice([deck, only_inn]))
    plus, minus = complex(a[1], a[2]), complex(b[1], b[2])
    assert m["cmrr_db"] == pytest.approx(20 * math.log10(abs(plus) / abs(plus + minus)), abs=0.5)
    # the mirror ties a five-transistor OTA's output to the supply: gain from it is close to one
    assert m["psrr_db"] == pytest.approx(m["gain_db"], abs=2)


def test_input_range_is_where_the_pair_stays_biased():
    vin = np.linspace(0, 1.8, 181)
    vout = np.where(vin > 1.5, 1.5, vin)
    tail = np.where(vin < 0.6, 0.5, 1.0)
    assert input_range(vin, vout, tail) == pytest.approx((0.6, 1.51), abs=0.011)
    x, top = hand_sizes("ota"), TOPOLOGIES["ota"]
    m = simulate(top, x, top.cl, 1.8, NOMINAL, ("range",))
    # below this input the tail source would need less voltage than its Vdsat
    vgs = 0.9 - m["op"]["M5"]["vds"]
    assert m["range_lo_v"] == pytest.approx(vgs + m["op"]["M5"]["vdsat"], abs=0.1)


def test_search_only_runs_the_analyses_it_needs():
    assert default_problem("ota").extras == ()
    p = default_problem("ota", noise_v=100e-6)
    assert p.extras == ("noise",)
    r = Sizer(p, effort="quick").run()
    assert r["feasible"] and max(c["metrics"]["noise_v"] for c in r["corners"]) <= 100e-6


# ---- mismatch


@pytest.mark.parametrize("key", TOPOLOGIES)
def test_monte_carlo_offset_follows_pelgrom(key):
    top, x, p = TOPOLOGIES[key], hand_sizes(key), default_problem(key)
    m = simulate(top, x, p.cl, 1.8)
    with ThreadPoolExecutor(4) as pool:
        run = lambda workers: monte_carlo(p, top.build(x), step_window(top, x, p.cl), 1, workers, pool)
        mc = run(4)
        assert run(1) == mc  # same seed, same answer, however the work is split
    # refer the threshold and mobility errors of every pair that matters to the input
    devices = {d.name: d for d in top.build(x).devices}
    variance = 0
    for name in ("M1", "M3", "M10") if key == "folded" else ("M1", "M3"):
        op, d = m["op"][name], devices[name]
        errors = (A_VT * op["gm"]) ** 2 + (A_MU * op["id"]) ** 2
        variance += errors / (d.w * d.l) / m["op"]["M1"]["gm"] ** 2
    sigma = math.sqrt(variance)
    # 200 samples pin a standard deviation to about 5%, so allow three of those
    assert mc["offset_sigma_v"] == pytest.approx(sigma, rel=0.15)
    assert mc["cmrr_p5_db"] < simulate(top, x, p.cl, 1.8, NOMINAL, ("rejection",))["cmrr_db"]


# ---- sensitivity


def test_sensitivity_matches_known_scaling():
    top, x = TOPOLOGIES["miller"], hand_sizes("miller")
    rows = sensitivity(top, x, lambda pts: simulate_many(top, [(s, NOMINAL) for s in pts], top.cl, 1.8, ("noise",)))
    effect = {r["name"]: r["effect"] for r in rows}
    assert set(effect) == {v.name for v in top.variables}
    # all branch currents mirror Ibias, so power follows it one for one
    assert effect["Ibias"]["power_w"] == pytest.approx(0.10, abs=0.01)
    # both bandwidth and slew go as 1/Cc, softened by parasitics
    assert -0.095 < effect["Cc"]["gbw_hz"] < -0.05 and -0.095 < effect["Cc"]["slew_v_s"] < -0.05
    # a resistor in series with a capacitor carries no DC current
    assert effect["Rz"]["power_w"] == pytest.approx(0, abs=1e-6)
    assert effect["Rz"]["gain_db"] == pytest.approx(0, abs=1e-3)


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

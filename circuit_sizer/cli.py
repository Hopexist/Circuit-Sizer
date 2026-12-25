"""Command line: run, ui, report, get-sky130."""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

from .optimizer import EFFORTS, Cancelled, Sizer, sweep
from .process import PROCESSES, ProcessMissing, install_sky130
from .simulator import NgspiceMissing
from .spec import METRICS, OBJECTIVES, Problem, Spec
from .topologies import TOPOLOGIES

FLAGS = {"gain": "gain_db", "gbw": "gbw_hz", "pm": "pm_deg", "slew": "slew_v_s",
         "cmrr": "cmrr_db", "psrr": "psrr_db", "range": "range_v", "max-noise": "noise_v",
         "max-power": "power_w", "max-area": "area_m2"}


def eng(value: float, unit: str = "") -> str:
    if unit == "dB":
        return f"{value:.1f} dB"
    if unit == "deg":
        return f"{value:.1f}°"
    if unit == "m2":
        return f"{value * 1e12:.0f} µm²"
    if unit == "V/s":
        return f"{value / 1e6:.3g} V/µs"
    for scale, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"),
                          (1e-6, "µ"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f")):
        if abs(value) >= scale * 0.9995:
            return f"{value / scale:.3g} {prefix}{unit}".rstrip()
    return f"{value:.3g} {unit}".rstrip()


def print_result(r: dict) -> None:
    specs, nominal = r["problem"]["specs"], r["nominal"]
    rows = [("", "Target", "Hand calc", "Sized", "Worst corner")]
    corners = [c["metrics"] for c in r["corners"]]
    hand = r["hand"]["nominal"]
    for key, (label, direction, unit) in METRICS.items():
        target = specs.get(key)
        pick = min if direction == "min" else max
        worst = pick(c[key] for c in corners) if all(corners) else None
        sign = "≥" if direction == "min" else "≤"
        shown = ["failed" if v is None else eng(v, unit)
                 for v in (hand and hand[key], nominal and nominal[key], worst)]
        rows.append((label, f"{sign} {eng(target, unit)}" if target else "—",
                     *shown))
    widths = [max(len(row[i]) for row in rows) for i in range(5)]
    print(f"\n{r['problem']['title']}, {eng(r['problem']['cl'], 'F')} load, {r['problem']['vdd']} V")
    for row in rows:
        print("  " + "  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip())
    print("\n  Device        W (µm)   L (µm)")
    for d in r["devices"]:
        print(f"  {d['name']:<3} {d['kind']:<4} {d['w'] * 1e6:>10.2f} {d['l'] * 1e6:>8.2f}   {d['role']}")
    for name in ("Ibias", "Cc", "Rz"):
        if name in r["sizes"]:
            print(f"  {name:<6} {eng(r['sizes'][name], {'I': 'A', 'C': 'F', 'R': 'Ω'}[name[0]])}")
    mc = r.get("mismatch")
    if mc:
        print(f"\nWith random mismatch, {mc['passed']} of {mc['samples']} samples meet every target. "
              f"Offset sigma {eng(mc['offset_sigma_v'], 'V')}.")
    where = "at every corner" if r["robust"] else "at the typical corner (others not checked against)"
    verdict = f"All targets met {where}." if r["feasible"] else f"NOT all targets met {where}."
    print(f"\n{verdict} {r['simulations']} simulations in {r['seconds']} s.\n{r['problem']['models']}")


def export_html(runs: list[dict], out: Path) -> None:
    """The UI page with results baked in; opens from disk, no server."""
    web = Path(__file__).parent / "web"
    page = (web / "index.html").read_text()
    for font in web.glob("*.woff2"):
        encoded = base64.b64encode(font.read_bytes()).decode()
        page = page.replace(f"url({font.name})", f"url(data:font/woff2;base64,{encoded})")
    data = json.dumps(runs, separators=(",", ":")).replace("<", "\\u003c")
    marker = '<script id="baked" type="application/json">[]</script>'
    if marker not in page:
        raise RuntimeError("web/index.html lost its data marker")
    out.write_text(page.replace(marker, marker.replace("[]", data)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="circuit-sizer", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="size an amplifier")
    run.add_argument("topology", choices=TOPOLOGIES)
    run.add_argument("--gain", type=float, help="dB")
    run.add_argument("--gbw", type=float, help="unity-gain bandwidth, Hz (20e6)")
    run.add_argument("--pm", type=float, help="phase margin, degrees")
    run.add_argument("--slew", type=float, help="V/s (10e6 is 10 V/µs)")
    run.add_argument("--cmrr", type=float, help="low-frequency common-mode rejection, dB")
    run.add_argument("--psrr", type=float, help="low-frequency supply rejection, dB")
    run.add_argument("--range", type=float, help="input range as a follower, V")
    run.add_argument("--max-noise", type=float, help="input noise, V rms (200e-6)")
    run.add_argument("--max-power", type=float, help="W")
    run.add_argument("--max-area", type=float, help="m²")
    run.add_argument("--cl", type=float, help="load, F (2e-12)")
    run.add_argument("--vdd", type=float, default=1.8)
    run.add_argument("--objective", choices=OBJECTIVES, default="power_w")
    run.add_argument("--effort", choices=EFFORTS, default="normal")
    run.add_argument("--nominal-only", action="store_true", help="check the typical corner only")
    run.add_argument("--sweep", action="store_true", help="also trace power against bandwidth")
    run.add_argument("--seed", type=int, default=1)
    run.add_argument("--out", type=Path, help="write the full result as JSON")
    run.add_argument("--process", choices=PROCESSES, default="generic180", help="transistor models")
    ui = sub.add_parser("ui", help="open the web app")
    ui.add_argument("--port", type=int, default=8180)
    ui.add_argument("--no-browser", action="store_true")
    rep = sub.add_parser("report", help="turn saved runs into one HTML file")
    rep.add_argument("runs", type=Path, nargs="+")
    rep.add_argument("-o", "--out", type=Path, default=Path("report.html"))
    sub.add_parser("get-sky130", help="download SkyWater's open SKY130 transistor models (38 MB)")
    args = ap.parse_args(argv)

    try:
        if args.cmd == "ui":
            from .server import serve
            return serve(args.port, not args.no_browser)
        if args.cmd == "report":
            export_html([json.loads(p.read_text()) for p in args.runs], args.out)
            print(f"Wrote {args.out}")
            return 0
        if args.cmd == "get-sky130":
            print(f"Installed SKY130 models in {install_sky130()}\nUse them with: circuit-sizer run miller --process sky130")
            return 0
        top = TOPOLOGIES[args.topology]
        targets = dict(top.defaults)
        for flag, metric in FLAGS.items():
            value = getattr(args, flag.replace("-", "_"))
            if value is not None:
                targets[metric] = value
        problem = Problem(args.topology, tuple(Spec(k, v) for k, v in targets.items()),
                          cl=args.cl or top.cl, vdd=args.vdd, objective=args.objective, process=args.process)

        def show(e):
            print(f"\r{e['stage']:<7} {e['simulations']:>6} simulations  "
                  f"{eng(e['nominal']['power_w'], 'W'):>8}  "
                  f"{'targets met' if e['feasible'] else 'not there yet'}   ",
                  end="", file=sys.stderr, flush=True)

        result = Sizer(problem, robust=not args.nominal_only, effort=args.effort,
                       seed=args.seed, progress=show).run()
        print(file=sys.stderr)
        if args.sweep:
            result["sweep"] = sweep(problem, result["sizes"], robust=not args.nominal_only,
                                    seed=args.seed)
        print_result(result)
        if args.out:
            args.out.write_text(json.dumps(result))
            print(f"Wrote {args.out}")
        return 0 if result["feasible"] else 1
    except (ValueError, NgspiceMissing, ProcessMissing) as err:
        print(f"circuit-sizer: {err}", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, Cancelled):
        print("\nStopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())

# Circuit Sizer

Give it targets for an amplifier (gain, bandwidth, phase margin, slew rate, load). It drives
[ngspice](https://ngspice.sourceforge.io) with SciPy until it finds transistor sizes that meet
them on the least power, then checks the design hot, cold, fast, slow and at ±10% supply.

**[See finished designs on the live site](https://hopexist.github.io/Circuit-Sizer/)**, with nothing to install.

[![A sized two-stage op-amp with its schematic and results](docs/screenshot.png)](https://hopexist.github.io/Circuit-Sizer/)

The example above: a two-stage op-amp driving 2 pF from 1.8 V.

| | Target | Hand calculation | Sized | Worst corner |
|---|---|---|---|---|
| DC gain | at least 70 dB | 80.1 dB | 71.4 dB | 70.4 dB |
| Unity-gain bandwidth | at least 20 MHz | 14.8 MHz (misses) | 28.0 MHz | 20.5 MHz |
| Phase margin | at least 60° | 67.5° | 69.0° | 60.1° |
| Slew rate | at least 10 V/µs | 14.5 V/µs | 10.4 V/µs | 10.0 V/µs |
| Power | lowest | 167 µW | 55.8 µW | 61.8 µW |

Lowest power leaves little spare: with random mismatch added, 133 of 200 copies of this design still
meet every target. Ask for more than you need if yield matters.

## Run it

```bash
./scripts/setup.sh            # installs ngspice and a .venv (Linux with apt, or macOS with Homebrew)
. .venv/bin/activate
circuit-sizer ui              # web app at http://127.0.0.1:8180
```

Or stay in the terminal:

```bash
circuit-sizer run miller --gain 70 --gbw 20e6 --pm 60 --slew 10e6 --cl 2e-12 --out run.json
circuit-sizer report run.json -o report.html    # one self-contained page to share
```

**Open run** in the app, or on the [live site](https://hopexist.github.io/Circuit-Sizer/), opens the same `run.json`.
**Print report** on the Transistors tab prints or saves a PDF of the whole design.
The app keeps its last 20 runs until you stop it, so reloading the page loses nothing.

To use real foundry transistors, download SkyWater's open 130 nm models once (38 MB) and pick them in
the app or on the command line:

```bash
circuit-sizer get-sky130
circuit-sizer run miller --process sky130
```

`circuit-sizer run` exits with 0 when every target is met and 1 when one is missed.

## How it works

1. **Hand calculation.** Square-law equations give a first guess.
2. **Global search.** Differential evolution explores sizes on a log scale. Each candidate gets a
   real ngspice bias point, AC sweep and step response.
3. **Refinement.** CMA-ES improves the best candidate, judged by its worst case over five process,
   voltage and temperature corners. A design tuned only at the typical corner usually fails at another.
4. **Mismatch.** 200 copies with random device differences show the offset spread and yield.

A design that meets every target always beats one that does not. When the
targets are impossible, it says which ones it missed.

You can also set targets for input noise, common-mode rejection, supply rejection and input range. The
search runs those extra analyses only when a target needs them; the final design always gets them all.

Three amplifiers are included: `miller` (two-stage, Miller-compensated), `ota` (five-transistor) and
`folded` (folded cascode, with its bias network).

## Limits

- The default transistor models are generic 180 nm-class BSIM3 cards written for this project. They
  behave plausibly but are **not a foundry PDK**. Do not tape out from these numbers.
- With SKY130 models the transistors are real, but wiring is left out and resistors and capacitors use
  generic tolerances. Mismatch covers threshold and mobility only.
- Mismatch is checked at the typical corner only. Offset is reported but cannot
  be a target yet.
- No layout parasitics yet. See the backlog in [docs/PLAN.md](docs/PLAN.md).
- The search is heuristic: a good design, not a proven optimum. At quick effort over ten seeds, all three
  amplifiers met their default targets every time, but worst-corner power varied: 64 to 73 µW for the
  op-amp, 105 to 111 µW for the OTA and 181 to 223 µW for the folded cascode.

## Development

`pytest -q` runs the tests against real ngspice in about three minutes. Run `circuit-sizer get-sky130`
first, or the SKY130 tests are skipped. Design decisions are in
[docs/PLAN.md](docs/PLAN.md).

The UI font is Barlow Semi Condensed, under the SIL Open Font License
([license](circuit_sizer/web/barlow-LICENSE.txt)).

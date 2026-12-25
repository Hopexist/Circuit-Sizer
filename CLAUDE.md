# Circuit Sizer

Sizes CMOS amplifiers by driving ngspice with SciPy. Give it targets (gain,
bandwidth, phase margin, slew rate, load); it returns transistor sizes that meet
them at the lowest power, then checks the result over PVT corners.

## Commands

```bash
./scripts/setup.sh                      # ngspice + .venv + dev tools (idempotent)
. .venv/bin/activate
circuit-sizer run miller --out run.json # size from the terminal
circuit-sizer ui                        # local web app on 127.0.0.1:8180
pytest -q                               # all tests; needs ngspice
ruff check .
python scripts/build_demo.py            # regenerate docs/index.html (slow, ~minutes)
```

## Map

- `circuit_sizer/spec.py`: `Spec`, `Problem`, and the cost function
- `circuit_sizer/topologies.py`: netlist, design variables, hand calculation per amplifier
- `circuit_sizer/simulator.py`: runs ngspice, turns raw output into metrics; corners live here
- `circuit_sizer/optimizer.py`: global search, refinement over corners, power/speed sweep
- `circuit_sizer/cma.py`: CMA-ES. `circuit_sizer/mismatch.py`: Monte Carlo
- `circuit_sizer/server.py`: stdlib HTTP server and JSON API for the UI
- `circuit_sizer/web/index.html`: the whole UI, no build step, no CDN
- `circuit_sizer/models/generic180.lib`: BSIM3v3 cards
- `circuit_sizer/process.py`: chooses transistor models; downloads and converts SKY130 (never commit those files)
- `circuit_sizer/sensitivity.py`: effect of a 10% change in each size
- `docs/PLAN.md`: design decisions and backlog. `docs/OVERNIGHT.md`: unattended-run prompt

## Rules

- **SPICE is the only source of truth.** Hand equations may seed the search. They never
  produce a number shown as a result.
- Report a missed spec as missed. Never loosen a target, test tolerance or corner to get a pass.
- The default model cards are generic, not a foundry PDK. Results always show `Process.note`, which says so.
- Same seed, same answer. Keep parallel evaluation order-independent.
- Everything in a netlist comes from validated numbers, never raw user strings.
- SI units everywhere in Python and JSON. Format only at the edges (CLI, UI).
- Geometry snaps to the 10 nm grid *before* simulation, so reported sizes are simulated sizes.
- Runtime dependencies are numpy and scipy only. The UI must work offline.
- A new topology needs: netlist, variables, hand calculation, schematic layout in the UI, and a
  test that sizes it.
- Decks share one ngspice process, because startup costs more than a simulation. Keep
  `set num_threads=1` in the driver: ngspice's OpenMP threads made parallel runs 40x slower.
- Slew rate is measured from the transient. Tail current over Cc reads high.
- ngspice quirks: SI suffix `m` is milli and `meg` is mega; `v(out)` in AC is complex; a failed
  operating point still exits 0, so check for missing output, not the exit code.

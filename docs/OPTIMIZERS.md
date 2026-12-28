# Which optimizer?

Six search methods on the three amplifiers with their default targets, eight seeds each. Every method
may simulate 1,500 circuits, except the Bayesian one, which gets 240 because its own arithmetic
grows quickly. Typical corner only, generic 180 nm models. Reproduce with
`python scripts/compare_optimizers.py 8`.

## What it shows

- **Our mix is not the winner at the typical corner.** CMA-ES alone has 0.4% to 1.6% lower median power on
  all three amplifiers, and evolution alone is lower on two of them (0.7% and 2.7%). These gaps are small
  next to the spread between seeds, and eight seeds are thin evidence.
- **Why we keep the mix.** The real job is the worst case over five corners, which this test leaves out
  and where the mix beat the earlier evolution and Nelder-Mead stages (see NIGHTLOG.md, item 0). CMA-ES
  alone was not tested there. It also had one bad op-amp run here: 76 µW, against 60 µW for the mix's worst.
- **Starting CMA-ES at the hand calculation meets targets quickly**: soonest on the two smaller
  amplifiers, second to Bayesian on the folded cascode.
- **Bayesian optimization uses few circuits but stops short.** With 240 circuits it always met the targets,
  at 12% to 22% more power than our mix had after 1,500. It would suit simulations that take minutes;
  here they take milliseconds.
- **Random search shows how hard each problem is.** It always solves the small amplifiers, but only one
  run in eight solves the folded cascode.

## Results

Methods that work in batches count a pass at the end of its batch, so "first pass" is rounded up to 40
circuits for evolution, 50 for random and 14 for CMA-ES. Nelder-Mead is deterministic, so its eight runs are identical.

### Two-stage Miller op-amp

| Method | Runs that met every target | Circuits until first pass (median) | Final power (median) | Range |
|---|---|---|---|---|
| Random | 8 of 8 | 100 | 218.4 µW | 112.9 to 342.8 |
| Nelder-Mead from the hand calculation | 8 of 8 | 153 | 56.9 µW | 56.9 to 56.9 |
| Differential evolution | 8 of 8 | 60 | 55.2 µW | 53.8 to 61.2 |
| CMA-ES from the hand calculation | 8 of 8 | 42 | 53.7 µW | 53.0 to 76.0 |
| Evolution, then CMA-ES (what we use) | 8 of 8 | 60 | 54.3 µW | 53.7 to 60.2 |
| Bayesian, 240 circuits | 8 of 8 | 44 | 66.1 µW | 59.0 to 294.6 |

### Five-transistor OTA

| Method | Runs that met every target | Circuits until first pass (median) | Final power (median) | Range |
|---|---|---|---|---|
| Random | 8 of 8 | 50 | 85.9 µW | 77.4 to 96.7 |
| Nelder-Mead from the hand calculation | 8 of 8 | 53 | 73.1 µW | 73.1 to 73.1 |
| Differential evolution | 8 of 8 | 40 | 71.6 µW | 71.4 to 72.2 |
| CMA-ES from the hand calculation | 8 of 8 | 14 | 71.8 µW | 71.7 to 72.4 |
| Evolution, then CMA-ES (what we use) | 8 of 8 | 40 | 72.1 µW | 71.2 to 73.1 |
| Bayesian, 240 circuits | 8 of 8 | 40 | 80.5 µW | 75.9 to 89.6 |

### Folded-cascode OTA

| Method | Runs that met every target | Circuits until first pass (median) | Final power (median) | Range |
|---|---|---|---|---|
| Random | 1 of 8 | – | 238.7 µW | 238.7 to 238.7 |
| Nelder-Mead from the hand calculation | 8 of 8 | 275 | 132.3 µW | 132.3 to 132.3 |
| Differential evolution | 8 of 8 | 240 | 125.1 µW | 122.8 to 129.5 |
| CMA-ES from the hand calculation | 8 of 8 | 105 | 126.5 µW | 123.5 to 129.4 |
| Evolution, then CMA-ES (what we use) | 8 of 8 | 240 | 128.6 µW | 124.4 to 133.3 |
| Bayesian, 240 circuits | 8 of 8 | 76 | 153.4 µW | 142.9 to 226.3 |

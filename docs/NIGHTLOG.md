# Night log

## Summary

**The whole backlog is done, and everything is on `claude/funny-ptolemy-3zorjq`.** No pull request was
opened, and `main` was not touched.

**New since last night**

- A third amplifier: folded cascode, 18 transistors including its bias network.
- Targets for noise, common-mode rejection, supply rejection and input range.
- 200 random-mismatch copies of every final design, with offset spread and yield.
- Optional real foundry transistors: `circuit-sizer get-sky130`, then pick SKY130.
- A table of what each size controls, and inversion and headroom for each device.
- A comparison of six optimizers: [OPTIMIZERS.md](OPTIMIZERS.md).

**Numbers** (simulated, generic models, default targets)

| | Before | After |
|---|---|---|
| Op-amp, quick effort, worst-corner power, mean of six seeds | 69.8 µW | 65.1 µW |
| Demo op-amp, normal effort, typical power | 57.5 µW | 55.8 µW |
| Quick runs that met every target, three amplifiers, ten seeds each | not measured | 30 of 30 |

**What is weak**

- **Yield.** The demo op-amp passes every corner, but only 133 of its 200 mismatch copies do. Lowest power
  leaves no margin. Yield is reported, not optimized.
- **Spread.** Quick effort still varies between seeds: 64 to 73 µW for the op-amp, 181 to 223 µW for the
  folded cascode.
- **Folded cascode at 200 MHz** misses its targets in the demo's power sweep, and is shown as a miss.

**Decisions to check**

1. SKY130 comes from a 38 MB PyPI package by gdsfactory, not SkyWater's own 1.3 GB build.
2. Flicker noise in the generic models is my estimate of typical parts, not measured data.
3. We keep evolution followed by CMA-ES, although CMA-ES alone did slightly better at the typical corner.

## Items 1 and 4: noise, CMRR, PSRR, input range

- **Changed:** four new metrics, usable as targets in the CLI and UI, plus noise and rejection charts.
  Done together because they share the same netlist plumbing.
- **Measured:** the white noise floor is 1.0 to 1.5 times the gm-only hand formula (body effect adds
  the rest); 1/f noise and total rms are within 15% of hand formulas. CMRR agrees with two separate
  single-input runs within 0.5 dB.
- **Decided:** noise is one number, rms from 1 Hz to 10 GHz as a follower, because it needs no
  arbitrary spot frequency. Flicker coefficients went down about 5x: the first values were well above
  my estimate of typical 180 nm parts (no measured data to fit).
- **Caught:** a follower tracks far below its real input range, because a starved amplifier still
  settles. The range now also requires the tail current to stay within 10%.
- **Weak:** rejection figures assume perfect matching.

## Item 2: Monte Carlo mismatch

- **Changed:** every final design is rebuilt 200 times with random threshold and mobility errors.
  Reports offset sigma, yield and 5th-percentile CMRR, with a histogram in the UI. Takes under a second.
- **Measured:** offset sigma is within 2% of Pelgrom hand analysis on both amplifiers (400 samples).
- **Worth knowing:** a quick-effort op-amp that passes all five corners had 181 of 200 samples pass.
  Slew sits right at its limit, and small bias devices make the tail current wander.
- **Weak:** coefficients are typical values, not measured ones. Typical corner only. Offset cannot be a
  target yet, because Monte Carlo inside the search would cost 200 times more.

## Item 0: quick effort too variable

- **Changed:** corner hardening (DE) and polish (Nelder-Mead) became one CMA-ES refinement stage. The
  penalty is softer, and the winner is picked feasible-first instead of through a jump in the cost.
- **Measured**, worst-corner power on the example op-amp over six seeds, 4,240 simulations each:
  before 65.2 to 77.4 µW (mean 69.8), after 63.7 to 68.8 µW (mean 65.1).
- **Tried and dropped:** CMA-ES with the old cliff (three of 18 runs stuck above 140 µW), a DE/CMA-ES
  mix, a shorter global search, a wider start.

## Item 3: folded cascode

- **Changed:** new `folded` amplifier: 18 transistors, 15 variables, and its bias network is real
  transistors, not ideal voltages.
- **Measured:** 70 dB, 50 MHz, 1 pF is met at every corner on 169 µW; the hand calculation draws
  322 µW and misses gain and bandwidth. The five-transistor OTA cannot reach that gain at all.
- **Added:** a test that the page can draw every device and show every metric the engine has.

## Item 6: operating view and sensitivity

- **Changed:** the device table shows inversion level and headroom. A new table shows what a 10%
  increase in each size does to seven metrics, coloured by whether it helps.
- **Measured:** power follows Ibias one for one; bandwidth and slew follow 1/Cc, softened by parasitics.
- **Learned from it:** in the example op-amp, slew is limited by the output stage current, not the tail.

## Item 7: SKY130 transistors

- **Changed:** `circuit-sizer get-sky130` downloads a pinned, checksummed 38 MB package from PyPI and
  converts its 1.8 V transistors. `--process sky130`, and a menu in the app, then use them.
  Nothing from SkyWater is stored in this repository.
- **Measured:** converted models give exactly the original files' currents (88 device and bias points,
  three corners, three temperatures; altering a card on purpose does change them). At quick effort all
  three amplifiers meet their default targets at every corner. The op-amp needs 74 µW, against about 60
  with the generic models.
- **Decided:** the PyPI package instead of the official 1.3 GB build. It is maintained by gdsfactory, not
  SkyWater.
- **Weak:** wiring is left out, on-chip R and C keep generic tolerances, and mismatch uses only
  SkyWater's threshold term.
- **Also fixed:** downloaded netlists now contain the models. Before, they pointed at a path on the
  machine that made them, so they could not be run elsewhere.

## Final pass: accessibility and clean clone

- **Accessibility:** axe-core found three kinds of problem (tables that could not be scrolled by keyboard,
  unnamed header cells, a form without a landmark). All fixed; it now reports none in light or dark.
- **Clean clone:** the README steps work from a fresh clone. ngspice was already installed, so its
  installation was not exercised there.
- **Dead code:** vulture found nothing to remove.

## Item 5: optimizer comparison

- **Changed:** `scripts/compare_optimizers.py` and [OPTIMIZERS.md](OPTIMIZERS.md): six methods, three
  amplifiers, eight seeds, typical corner.
- **Measured:** our mix always meets the targets but is not the best here. CMA-ES alone uses 0.4% to 1.6%
  less power (median), with one bad run in 24.
- **Decided:** keep the mix, because the gap is small and the comparison leaves out the five corners.
- **Worth trying next:** CMA-ES alone, from the hand calculation, judged over all corners.
- Run times are left out of the table because other jobs shared the machine.

## Final pass: ten seeds

- **Measured**, quick effort, worst-corner power: op-amp 63.7 to 73.3 µW (mean 66.4), OTA 105.4 to 110.5
  (mean 107.8), folded cascode 180.7 to 223.1 (mean 192.0). All 30 runs met every target.
- **Corrects item 0:** its six seeds suggested a spread of 8%. Ten seeds show about 15%.

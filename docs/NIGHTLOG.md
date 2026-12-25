# Night log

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

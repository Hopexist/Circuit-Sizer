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

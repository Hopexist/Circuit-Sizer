# Plan

## Goal

Automate the loop an analog designer runs by hand: guess sizes, simulate, look at gain,
bandwidth, phase margin and power, adjust, repeat.

## Decisions

| Question | Choice | Why |
|---|---|---|
| Simulator interface | Batches of decks per `ngspice -b` process | A few ms per candidate; a crash only costs a re-run of its batch |
| Device model | BSIM3v3, generic 180 nm-class | Level 1 has no weak inversion, so an optimizer "wins" by growing W forever. BSIM3 caps gm/Id near 26 /V |
| Open-loop testbench | DC feedback through 1 GH, AC-grounded through 1 GF | Finds the operating point itself, leaves the AC loop open |
| Global search | Differential evolution, log-scaled variables | No gradients, tolerates failed bias points, batches well |
| Refinement | CMA-ES over all corners from the best point | Learns which sizes move together, runs in batches, ignores cost scale. Beat DE plus Nelder-Mead on the same budget |
| Constraints | Relative shortfall, L1 penalty | One scale for dB, Hz and degrees; exact for a large enough weight. The winner is picked feasible-first, so the cost needs no cliff |
| Bias sanity | Every device must keep 50 mV beyond Vdsat | Stops designs that meet AC specs in triode |
| Robustness | Refinement judges the worst case over five PVT corners | Nominal-only optima sit on the constraint edge and fail at slow/hot |
| Slew rate | Measured on both edges of a follower step, for every candidate | Tail current over Cc read 14% high on the falling edge |
| UI | One HTML file, stdlib server | Works offline; the same file is the static demo |

## Phases (all done)

1. Models and testbench, checked against textbook behaviour
2. Engine: spec, topologies, simulator, optimizer
3. CLI and tests
4. Web UI: live schematic, replay, response plots, corners
5. Static demo and CI

## Backlog

Ordered by value. `docs/OVERNIGHT.md` works through this list.

0. ~~Quick effort varies by about 20% in power between seeds~~ Done: 7% less power over six seeds on the
   same budget. Over ten seeds the spread is still 64 to 73 µW
1. ~~Input-referred noise (`.noise`) as a metric and a spec~~ Done. Integrated as a follower, where output
   noise equals input noise. Checked against the SPICE2 thermal and flicker equations
2. ~~Monte Carlo mismatch (Pelgrom) on offset, rejection and yield~~ Done. 200 samples at the typical
   corner on every final design. Offset sigma checked against Pelgrom hand analysis
3. ~~Folded-cascode OTA topology~~ Done, with its bias network as real transistors so corners are fair
4. ~~CMRR, PSRR and input common-mode range~~ Done. CMRR checked by driving each input separately. Input
   range needs the tail current held as well as tracking
5. ~~Optimizer comparison: DE, CMA-ES style, Bayesian; evaluations to feasibility~~ Done: [OPTIMIZERS.md](OPTIMIZERS.md)
6. ~~Per-device gm/Id view and design-space sensitivity~~ Done. A 10% change in each size, by central
   difference; checked where the scaling is known (power follows Ibias, bandwidth follows 1/Cc)
7. ~~Optional SKY130 model support, downloaded by the user~~ Done: `circuit-sizer get-sky130`. The models are
   converted to plain numbers, one card per geometry bin. Checked: drain currents equal the original files' on
   88 device and bias points at three corners and three temperatures

# Overnight prompt

Paste everything below the line into a new Claude Code session on this repository.

---

Work on Circuit Sizer unattended through the night. I am asleep: do not ask me anything
and do not wait for me. When something is ambiguous, choose the sensible option, write
down why, and continue.

**What you may do without asking:** edit anything in this repository, install packages
inside this environment, run anything locally, commit, and push to your working branch.

**What you may not do:** push to `main`, merge, force-push, rewrite history, change
repository settings, touch other repositories, spend money, or publish anything outside
this repository. If a step needs one of these or a login you lack, log it and move on.

**Start**
1. Read `CLAUDE.md` and `docs/PLAN.md`. Run `./scripts/setup.sh`, then `ruff check .` and
   `pytest -q`. Fix anything red first.
2. If `docs/NIGHTLOG.md` exists, read it and carry on from where it stops. Otherwise create it.

**Loop.** Take the top unfinished backlog item in `docs/PLAN.md`, then:
1. Write two or three lines in `docs/PLAN.md`: the approach and how you will know it works.
2. Build it through every layer it touches: engine, CLI, server, UI, tests, README.
3. Check the physics independently: compare against a hand formula or a second ngspice
   testbench, and put that comparison in a test.
4. If the UI changed, run it in the installed Chromium, look at screenshots at 1440 px and
   390 px in light and dark, and fix what looks wrong. Use the frontend-design and dataviz skills.
5. Review your own diff for bugs. Run `ruff check .` and the full `pytest -q`.
6. Only when green: commit with a clear message, push to the working branch, tick the item in
   `docs/PLAN.md`, and add an entry to `docs/NIGHTLOG.md`: what changed, what you measured,
   what you decided and why, what is still weak.

**Rules**
- Never weaken a test, target, corner or tolerance to get green. Never report a number that
  did not come from a simulation you ran.
- Same failure three times: revert to the last green commit, log what you tried, take the next item.
- Keep runs under ten minutes each. Clean up processes you start. Commit small and often: the
  machine can disappear and only pushed work survives.
- If results change, rebuild the demo with `python scripts/build_demo.py`.
- If the backlog runs out, do one pass each on: reproducing the README from a clean clone,
  optimizer reliability over ten seeds, accessibility, and dead code. Then stop. Do not invent
  features to fill time.

**Finish** (backlog done, or you are running low on room): make sure the last commit is green and
pushed, then put a summary at the top of `docs/NIGHTLOG.md` that I can read in two minutes: what
works now, before and after numbers, what failed, and the decisions I should check. Reply with
that same summary.

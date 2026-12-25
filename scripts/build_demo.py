"""Size the example amplifiers and bake them into docs/index.html (the static demo).

    python scripts/build_demo.py            # simulate, then build (several minutes)
    python scripts/build_demo.py --page     # rebuild the page from docs/runs/*.json
"""

import json
import sys
from pathlib import Path

from circuit_sizer.cli import export_html, print_result
from circuit_sizer.optimizer import Sizer, sweep
from circuit_sizer.spec import Problem, Spec
from circuit_sizer.topologies import TOPOLOGIES

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "docs" / "runs"
EXAMPLES = {
    "miller-20mhz": ("miller", {}, 2e-12),
    "miller-sensor": ("miller", {"gain_db": 75, "gbw_hz": 1e6, "pm_deg": 60, "slew_v_s": 0.5e6}, 5e-12),
    "ota-50mhz": ("ota", {}, 1e-12),
    "folded-50mhz": ("folded", {}, 1e-12),
}


def main() -> int:
    RUNS.mkdir(parents=True, exist_ok=True)
    if "--page" not in sys.argv:
        for name, (key, targets, cl) in EXAMPLES.items():
            specs = targets or TOPOLOGIES[key].defaults
            problem = Problem(key, tuple(Spec(k, v) for k, v in specs.items()), cl=cl)
            result = Sizer(problem).run()
            print_result(result)
            result["sweep"] = sweep(problem, result["sizes"])
            (RUNS / f"{name}.json").write_text(json.dumps(result, separators=(",", ":")))
    export_html([json.loads((RUNS / f"{n}.json").read_text()) for n in EXAMPLES], ROOT / "docs" / "index.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Local web app: serves the UI and a small JSON API. Standard library only.

GET  /api/info          topologies, defaults, limits
POST /api/jobs          start a run; body is {topology, specs, cl, vdd, ...}
GET  /api/jobs/<id>?from=N   state plus history entries from N on
POST /api/jobs/<id>/cancel
POST /api/jobs/<id>/sweep    trace power against bandwidth for a finished run
"""

from __future__ import annotations

import json
import shutil
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .optimizer import EFFORTS, Cancelled, Sizer, problem_dict, sweep
from .process import PROCESSES
from .spec import METRICS, OBJECTIVES, Problem, Spec
from .topologies import TOPOLOGIES

WEB = Path(__file__).parent / "web"
TYPES = {".html": "text/html; charset=utf-8", ".woff2": "font/woff2"}
MAX_BODY = 20_000
KEEP_JOBS = 20


class Job:
    def __init__(self, problem: Problem, robust: bool, effort: str, seed: int):
        self.problem, self.robust, self.seed = problem, robust, seed
        self.state = "running"  # running | done | failed | cancelled
        self.error = None
        self.hidden = False  # removed from the page, but kept so that it can be undone
        self.history: list[dict] = []
        self.result: dict | None = None
        self.sweep_state = "idle"  # idle | running | done | failed | cancelled
        self.sweep_points: list[dict] = []
        self.stop = threading.Event()
        self.sizer = Sizer(problem, robust=robust, effort=effort, seed=seed,
                           progress=self.history.append, cancelled=self.stop.is_set)

    def run(self):
        try:
            self.result = self.sizer.run()
            self.state = "done"
        except Cancelled:
            self.state = "cancelled"
        except Exception as err:  # noqa: BLE001 - shown in the UI
            self.error, self.state = str(err), "failed"

    def run_sweep(self):
        try:
            points = sweep(self.problem, self.result["sizes"], robust=self.robust, seed=self.seed,
                           on_point=self.sweep_points.append, cancelled=self.stop.is_set)
            self.sweep_points = points
            self.result["sweep"] = points
            self.sweep_state = "done"
        except Cancelled:
            self.sweep_state = "cancelled"
        except Exception as err:  # noqa: BLE001
            self.error, self.sweep_state = str(err), "failed"


class Jobs:
    """One simulation workload at a time: runs would only slow each other down."""

    def __init__(self):
        self.lock = threading.Lock()
        self.jobs: dict[str, Job] = {}
        self.count = 0

    def busy(self) -> bool:
        return any(j.state == "running" or j.sweep_state == "running" for j in self.jobs.values())

    def listing(self) -> list[dict]:
        """Runs worth showing again after the page reloads, oldest first."""
        with self.lock:
            kept = [(k, j) for k, j in self.jobs.items() if j.state == "running" or (j.state == "done" and not j.hidden)]
        return [{"id": k, "state": j.state, "sweep_state": j.sweep_state, "problem": problem_dict(j.problem),
                 "robust": j.robust, "effort": j.sizer.effort_name} for k, j in kept]

    def start(self, job: Job) -> str | None:
        with self.lock:
            if self.busy():
                return None
            self.count += 1
            key = str(self.count)
            self.jobs[key] = job
            for old in list(self.jobs)[:-KEEP_JOBS]:
                del self.jobs[old]
        threading.Thread(target=job.run, daemon=True).start()
        return key

    def start_sweep(self, job: Job) -> bool:
        with self.lock:
            if self.busy() or job.state != "done":
                return False
            job.stop.clear()
            job.sweep_state, job.sweep_points = "running", []
        threading.Thread(target=job.run_sweep, daemon=True).start()
        return True


def parse_request(body: dict) -> Job:
    """Everything that reaches a netlist passes through float() and Problem's checks here."""
    if not isinstance(body, dict):
        raise TypeError("expected a JSON object")
    top = TOPOLOGIES.get(body.get("topology"))
    if top is None:
        raise ValueError("unknown topology")
    specs = body.get("specs") or {}
    if not isinstance(specs, dict):
        raise TypeError("specs must be an object")
    problem = Problem(
        top.key, tuple(Spec(k, float(v)) for k, v in specs.items() if v is not None),
        cl=float(body.get("cl", top.cl)), vdd=float(body.get("vdd", 1.8)),
        objective=body.get("objective", "power_w"), process=body.get("process", "generic180"),
    )
    effort = body.get("effort", "quick")
    if effort not in EFFORTS:
        raise ValueError("unknown effort")
    seed = int(body.get("seed", 1))
    if not 0 <= seed < 2**32:
        raise ValueError("seed must be a non-negative integer")
    return Job(problem, bool(body.get("robust", True)), effort, seed)


def devices(topology) -> list[dict]:
    """Names, kinds and roles only: enough to draw the schematic before anything is sized."""
    circuit = topology.build({v.name: v.lo for v in topology.variables})
    return [{"name": d.name, "kind": d.kind, "role": d.role} for d in circuit.devices]


def info() -> dict:
    return {
        "ngspice": shutil.which("ngspice") is not None,
        "topologies": {k: {"title": t.title, "specs": t.defaults, "cl": t.cl, "devices": devices(t)}
                       for k, t in TOPOLOGIES.items()},
        "processes": {k: {"title": p.title, "note": p.note, "installed": p.available()} for k, p in PROCESSES.items()},
        "metrics": {k: {"label": m[0], "direction": m[1]} for k, m in METRICS.items()},
        "objectives": {k: v[0] for k, v in OBJECTIVES.items()},
    }


def make_handler(jobs: Jobs):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status: int, body: bytes, kind: str = "application/json"):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def json(self, data, status: int = 200):
            self.reply(status, json.dumps(data, separators=(",", ":")).encode())

        def error(self, status: int, message: str):
            self.json({"error": message}, status)

        def local(self) -> bool:
            """Refuse other hostnames, so a web page cannot reach us by DNS rebinding."""
            host = urlsplit("//" + self.headers.get("Host", "")).hostname
            if host in ("127.0.0.1", "localhost"):
                return True
            self.error(403, "This server only answers local requests.")
            return False

        def job(self, key: str) -> Job | None:
            job = jobs.jobs.get(key)
            if job is None:
                self.error(404, "That run is no longer in memory.")
            return job

        def do_GET(self):
            if not self.local():
                return
            url = urlsplit(self.path)
            parts = url.path.strip("/").split("/")
            if url.path == "/api/info":
                self.json(info())
            elif url.path == "/api/jobs":
                self.json(jobs.listing())
            elif parts[:2] == ["api", "jobs"] and len(parts) == 3:
                job = self.job(parts[2])
                if job:
                    start = parse_qs(url.query).get("from", ["0"])[0]
                    state = job.state  # read first: history is complete once this says done
                    self.json({
                        "state": state, "error": job.error, "simulations": job.sizer.simulations,
                        "planned": job.sizer.planned, "stage": job.sizer.stage,
                        "history": job.history[int(start) if start.isdigit() else 0:],
                        # history is sent incrementally above, so do not repeat it here
                        "result": job.result and {k: v for k, v in job.result.items() if k != "history"},
                        "sweep_state": job.sweep_state, "sweep": job.sweep_points,
                    })
            else:
                name = "index.html" if url.path == "/" else parts[-1]
                path = WEB / name
                if len(parts) == 1 and path.suffix in TYPES and path.is_file():
                    self.reply(200, path.read_bytes(), TYPES[path.suffix])
                else:
                    self.error(404, "Not found")

        def do_POST(self):
            if not self.local():
                return
            # A cross-site form cannot send this type without a CORS preflight, which we never grant.
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.error(415, "Send JSON.")
            length = self.headers.get("Content-Length", "0")
            if not length.isdigit() or int(length) > MAX_BODY:
                return self.error(413, "Request too large.")
            raw = self.rfile.read(int(length))
            parts = self.path.strip("/").split("/")
            if parts == ["api", "jobs"]:
                try:
                    job = parse_request(json.loads(raw or b"{}"))
                except (ValueError, TypeError, OverflowError) as err:
                    return self.error(400, str(err))
                key = jobs.start(job)
                if key is None:
                    return self.error(409, "Another run is in progress. Stop it first.")
                return self.json({"id": key}, 201)
            if parts[:2] == ["api", "jobs"] and len(parts) == 4:
                job = self.job(parts[2])
                if job is None:
                    return None
                if parts[3] == "cancel":
                    job.stop.set()
                    return self.json({"ok": True})
                if parts[3] in ("hide", "show"):
                    job.hidden = parts[3] == "hide"
                    return self.json({"ok": True})
                if parts[3] == "sweep":
                    if not job.problem.target("gbw_hz", 0):
                        return self.error(400, "Set a bandwidth target first.")
                    if not jobs.start_sweep(job):
                        return self.error(409, "Another run is in progress. Stop it first.")
                    return self.json({"ok": True}, 202)
            return self.error(404, "Not found")

    return Handler


def make_server(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(Jobs()))
    server.daemon_threads = True
    return server


def serve(port: int, open_browser: bool = True) -> int:
    try:
        server = make_server(port)
    except OSError as err:
        print(f"Cannot listen on port {port}: {err.strerror}. Try --port with another number.")
        return 2
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Circuit Sizer is running at {url}  (Ctrl+C to stop)")
    if shutil.which("ngspice") is None:
        print("ngspice is missing: runs will fail until you install it (./scripts/setup.sh).")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0

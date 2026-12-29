import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from circuit_sizer.server import make_server


@pytest.fixture(scope="module")
def base():
    server = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def call(url, body=None, headers=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data, {"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def wait(url, done, limit=90):
    end = time.time() + limit
    while time.time() < end:
        state = json.loads(call(url)[1])
        if done(state):
            return state
        time.sleep(0.2)
    raise AssertionError("timed out")


def test_serves_page_and_info(base):
    status, page = call(base + "/")
    assert status == 200 and b"Circuit Sizer" in page
    info = json.loads(call(base + "/api/info")[1])
    assert set(info["topologies"]) == {"miller", "ota", "folded"}
    assert {d["kind"] for d in info["topologies"]["ota"]["devices"]} == {"nch", "pch"}


def test_does_not_serve_other_files(base):
    for path in ("/../server.py", "/..%2fserver.py", "/server.py", "/models/generic180.lib"):
        assert call(base + path)[0] == 404


@pytest.mark.parametrize("body", [
    [], {"topology": "x"}, {"topology": "ota", "specs": {"gain_db": "1\n.shell id"}},
    {"topology": "ota", "cl": "nan"}, {"topology": "ota", "specs": {"nope": 1}},
    {"topology": "ota", "specs": [1]}, {"topology": ["ota"]}, {"topology": "ota", "objective": []},
])
def test_rejects_bad_requests(base, body):
    status, reply = call(base + "/api/jobs", body)
    assert status == 400 and json.loads(reply)["error"]


def test_refuses_foreign_hosts_and_form_posts(base):
    assert call(base + "/api/info", headers={"Host": "evil.example"})[0] == 403
    assert call(base + "/api/jobs", {}, {"Content-Type": "text/plain"})[0] == 415


def test_run_conflict_cancel_and_finish(base):
    ota = {"topology": "ota", "specs": {"gain_db": 38, "gbw_hz": 2e7}, "robust": False, "effort": "quick"}
    first = json.loads(call(base + "/api/jobs", {**ota, "effort": "thorough"})[1])["id"]
    assert call(base + "/api/jobs", ota)[0] == 409
    call(f"{base}/api/jobs/{first}/cancel", {})
    assert wait(f"{base}/api/jobs/{first}", lambda s: s["state"] != "running")["state"] == "cancelled"
    second = json.loads(call(base + "/api/jobs", ota)[1])["id"]
    done = wait(f"{base}/api/jobs/{second}", lambda s: s["state"] != "running")
    assert done["state"] == "done" and done["result"]["feasible"] and done["history"]
    assert 0 < done["simulations"] <= done["planned"] and done["stage"] == "checks"
    # a reloaded page finds finished runs, without the cancelled one
    kept = json.loads(call(base + "/api/jobs")[1])
    assert [j["id"] for j in kept] == [second] and kept[0]["problem"] == done["result"]["problem"]
    call(f"{base}/api/jobs/{second}/hide", {})
    assert json.loads(call(base + "/api/jobs")[1]) == []
    call(f"{base}/api/jobs/{second}/show", {})
    assert json.loads(call(base + "/api/jobs")[1]) == kept
    tail = json.loads(call(f"{base}/api/jobs/{second}?from={len(done['history']) - 1}")[1])
    assert len(tail["history"]) == 1
    # a sweep blocks new runs, so it has to be stoppable, and restartable afterwards
    url = f"{base}/api/jobs/{second}"
    assert call(url + "/sweep", {})[0] == 202
    assert call(base + "/api/jobs", ota)[0] == 409
    call(url + "/cancel", {})
    assert wait(url, lambda s: s["sweep_state"] != "running")["sweep_state"] == "cancelled"
    assert call(url + "/sweep", {})[0] == 202
    call(url + "/cancel", {})
    wait(url, lambda s: s["sweep_state"] != "running")

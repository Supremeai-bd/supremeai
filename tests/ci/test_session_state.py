"""session_state (C6): init/done/resume, atomicity, corrupt-state safety."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/session_state.py"


def _load():
    spec = importlib.util.spec_from_file_location("session_state_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


session = _load()


def test_init_mark_resume_flow(tmp_path):
    path = tmp_path / "state.json"
    state = session.new_state("deploy 42", ["snapshot", "build", "verify"])
    session.save_state(path, state)
    assert [s["id"] for s in session.pending_steps(state)] == ["snapshot", "build", "verify"]
    session.mark_step(state, "snapshot", "done", "snap taken")
    session.save_state(path, state)
    loaded = session.load_state(path)
    assert session.summarize(loaded) == {"task": "deploy 42", "total": 3, "done": 1,
                                         "failed": 0, "pending": ["build", "verify"]}
    step = next(s for s in loaded["steps"] if s["id"] == "snapshot")
    assert step["evidence"] == "snap taken" and step["updated_at"]


def test_unknown_step_and_bad_init_rejected():
    state = session.new_state("t", ["a"])
    try:
        session.mark_step(state, "zzz", "done")
        raise AssertionError("unknown step should raise")
    except session.StateError:
        pass
    for task, steps in (("t", []), ("t", ["a", "a"])):
        try:
            session.new_state(task, steps)
            raise AssertionError("bad steps should raise")
        except session.StateError:
            pass


def test_corrupt_and_missing_state(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    for target in (bad, tmp_path / "missing.json"):
        try:
            session.load_state(target)
            raise AssertionError("should raise StateError")
        except session.StateError:
            pass


def test_cli_roundtrip_and_overwrite_refusal(tmp_path, capsys):
    path = str(tmp_path / "s.json")
    assert session.main(["init", "--file", path, "--task", "t",
                         "--steps", "a,b"]) == 0
    capsys.readouterr()
    # overwrite refusal (no --force)
    assert session.main(["init", "--file", path, "--steps", "x"]) == 1
    assert session.main(["done", "--file", path, "a", "--evidence", "ev"]) == 0
    capsys.readouterr()
    assert session.main(["--json", "resume", "--file", path]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["pending"] == ["b"] and report["done"] == 1
    assert session.main(["status", "--file", path]) == 0
    assert session.main(["done", "--file", path, "nope"]) == 2
    # --force overwrite works
    assert session.main(["init", "--file", path, "--steps", "only", "--force"]) == 0


def test_no_temp_leftovers_after_save(tmp_path):
    path = tmp_path / "s.json"
    session.save_state(path, session.new_state("t", ["a"]))
    leftovers = [p.name for p in tmp_path.iterdir() if p.name != "s.json"]
    assert leftovers == []
    # corrupt via CLI → exit 2, stdout has no partial JSON success claim
    path.write_text("not json", encoding="utf-8")
    assert session.main(["status", "--file", str(path)]) == 2

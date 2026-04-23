from pathlib import Path
import subprocess
import sys
import time
from multiprocessing import Process, Queue

import pytest

from scripts.goal_loop import GoalLoop, LoopConfig


def test_goal_loop_stops_when_criteria_met(tmp_path: Path):
    loop = GoalLoop(
        goal="collect monthly files",
        criteria={"done": True},
        config=LoopConfig(max_attempts=3, check_interval_seconds=0, state_dir=tmp_path),
    )

    result = loop.run(lambda: {"done": True, "items": 12})

    assert result.success is True
    assert result.status == "success"
    assert result.attempts == 1
    assert result.result["items"] == 12
    assert result.criteria_report["passed"] is True


def test_goal_loop_records_max_attempts(tmp_path: Path):
    loop = GoalLoop(
        goal="collect monthly files",
        criteria={"done": True},
        config=LoopConfig(max_attempts=2, check_interval_seconds=0, state_dir=tmp_path),
    )

    result = loop.run(lambda: {"done": False})

    assert result.success is False
    assert result.status == "max_attempts_reached"
    assert result.attempts == 2
    assert result.criteria_report["passed"] is False


def test_goal_loop_persists_state_between_attempts(tmp_path: Path):
    loop = GoalLoop(
        goal="collect monthly files",
        criteria={"items": ">= 2"},
        config=LoopConfig(max_attempts=3, check_interval_seconds=0, state_dir=tmp_path),
    )

    attempts = {"count": 0}

    def task():
        attempts["count"] += 1
        return {"items": attempts["count"]}

    result = loop.run(task)

    assert result.success is True
    state = loop.load_state()
    assert state["attempts"] == 2
    assert state["terminal_status"] == "success"
    assert state["last_result"]["items"] == 2


def test_goal_loop_trips_circuit_breaker(tmp_path: Path):
    loop = GoalLoop(
        goal="collect monthly files",
        criteria={"done": True},
        config=LoopConfig(max_attempts=5, check_interval_seconds=0, max_consecutive_failures=2, state_dir=tmp_path),
    )

    def task():
        raise RuntimeError("temporary failure")

    result = loop.run(task)

    assert result.success is False
    assert result.status == "circuit_breaker_tripped"
    assert result.attempts == 2
    assert result.criteria_report["reason"] == "task_exception"


def test_goal_loop_resumes_from_existing_state(tmp_path: Path):
    loop = GoalLoop(
        goal="collect monthly files",
        criteria={"items": ">= 3"},
        config=LoopConfig(max_attempts=5, check_interval_seconds=0, state_dir=tmp_path),
    )
    loop.save_state({
        "goal": "collect monthly files",
        "attempts": 2,
        "consecutive_failures": 0,
        "terminal_status": None,
        "last_result": {"items": 2},
        "criteria_report": {"passed": False, "reason": "criteria_checked", "details": {}},
    })

    result = loop.run(lambda: {"items": 3}, resume=True)

    assert result.success is True
    assert result.attempts == 3


def test_goal_loop_runs_custom_checker(tmp_path: Path):
    def checker(result, criteria):
        actual = result.get("score", 0)
        expected = criteria["min_score"]
        return {
            "passed": actual >= expected,
            "reason": "custom_checker",
            "details": {"actual": actual, "expected": expected},
        }

    loop = GoalLoop(
        goal="score batch results",
        criteria={"min_score": 80},
        checker=checker,
        config=LoopConfig(max_attempts=3, check_interval_seconds=0, state_dir=tmp_path),
    )

    result = loop.run(lambda: {"score": 85})

    assert result.success is True
    assert result.criteria_report["reason"] == "custom_checker"
    assert result.criteria_report["details"]["actual"] == 85


def test_template_runner_executes_from_repo_root(tmp_path: Path):
    repo_root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, "templates/long_task_runner.py"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )

    assert proc.returncode == 0, proc.stderr
    assert '"status": "success"' in proc.stdout


def test_resume_does_not_rerun_completed_task(tmp_path: Path):
    loop = GoalLoop(
        goal="collect monthly files",
        criteria={"done": True},
        config=LoopConfig(max_attempts=5, check_interval_seconds=0, state_dir=tmp_path),
    )
    loop.save_state({
        "goal": "collect monthly files",
        "attempts": 3,
        "consecutive_failures": 0,
        "terminal_status": "success",
        "last_result": {"done": True, "items": 3},
        "criteria_report": {"passed": True, "reason": "criteria_checked", "details": {}},
    })

    calls = {"count": 0}

    def task():
        calls["count"] += 1
        return {"done": True, "items": 999}

    result = loop.run(task, resume=True)

    assert calls["count"] == 0
    assert result.success is True
    assert result.attempts == 3
    assert result.result["items"] == 3


def test_resume_does_not_rerun_terminal_failure(tmp_path: Path):
    loop = GoalLoop(
        goal="collect monthly files",
        criteria={"done": True},
        config=LoopConfig(max_attempts=5, check_interval_seconds=0, state_dir=tmp_path),
    )
    loop.save_state({
        "goal": "collect monthly files",
        "attempts": 5,
        "consecutive_failures": 0,
        "terminal_status": "max_attempts_reached",
        "last_result": {"done": False, "items": 2},
        "criteria_report": {"passed": False, "reason": "criteria_checked", "details": {}},
    })

    calls = {"count": 0}

    def task():
        calls["count"] += 1
        return {"done": True}

    result = loop.run(task, resume=True)

    assert calls["count"] == 0
    assert result.success is False
    assert result.status == "max_attempts_reached"
    assert result.attempts == 5


def test_resume_with_mismatched_goal_ignores_old_terminal_state(tmp_path: Path):
    loop = GoalLoop(
        goal="new goal",
        criteria={"done": True},
        config=LoopConfig(max_attempts=3, check_interval_seconds=0, state_dir=tmp_path),
    )
    loop.save_state({
        "goal": "old goal",
        "attempts": 9,
        "consecutive_failures": 0,
        "terminal_status": "success",
        "last_result": {"done": True, "items": 99},
        "criteria_report": {"passed": True, "reason": "criteria_checked", "details": {}},
    })

    calls = {"count": 0}

    def task():
        calls["count"] += 1
        return {"done": True, "items": 1}

    result = loop.run(task, resume=True)

    assert calls["count"] == 1
    assert result.success is True
    assert result.attempts == 1
    assert result.result["items"] == 1


def test_resume_with_invalid_json_state_starts_fresh(tmp_path: Path):
    loop = GoalLoop(
        goal="collect monthly files",
        criteria={"done": True},
        config=LoopConfig(max_attempts=2, check_interval_seconds=0, state_dir=tmp_path),
    )
    loop.config.state_path.write_text("{not-json", encoding="utf-8")

    calls = {"count": 0}

    def task():
        calls["count"] += 1
        return {"done": True, "items": 1}

    result = loop.run(task, resume=True)

    assert calls["count"] == 1
    assert result.success is True
    assert result.attempts == 1


def test_resume_with_invalid_state_shape_starts_fresh(tmp_path: Path):
    loop = GoalLoop(
        goal="collect monthly files",
        criteria={"done": True},
        config=LoopConfig(max_attempts=2, check_interval_seconds=0, state_dir=tmp_path),
    )
    loop.config.state_path.write_text('[1, 2, 3]', encoding='utf-8')

    calls = {"count": 0}

    def task():
        calls["count"] += 1
        return {"done": True}

    result = loop.run(task, resume=True)

    assert calls["count"] == 1
    assert result.success is True
    assert result.attempts == 1


def test_custom_checker_string_passed_value_is_not_treated_as_true(tmp_path: Path):
    def checker(result, criteria):
        return {"passed": "false", "reason": "custom_checker", "details": {"raw": "false"}}

    loop = GoalLoop(
        goal="score batch results",
        criteria={"min_score": 80},
        checker=checker,
        config=LoopConfig(max_attempts=1, check_interval_seconds=0, state_dir=tmp_path),
    )

    result = loop.run(lambda: {"score": 85})

    assert result.success is False
    assert result.status == "max_attempts_reached"
    assert result.criteria_report["passed"] is False


def test_custom_checker_invalid_type_raises_type_error(tmp_path: Path):
    def checker(result, criteria):
        return "bad"

    loop = GoalLoop(
        goal="score batch results",
        criteria={"min_score": 80},
        checker=checker,
        config=LoopConfig(max_attempts=1, check_interval_seconds=0, state_dir=tmp_path),
    )

    with pytest.raises(TypeError):
        loop.criteria.check({"score": 85})


def test_resume_with_changed_criteria_ignores_old_success(tmp_path: Path):
    loop = GoalLoop(
        goal="same goal",
        criteria={"items": ">= 5"},
        config=LoopConfig(max_attempts=3, check_interval_seconds=0, state_dir=tmp_path),
    )
    old_loop = GoalLoop(
        goal="same goal",
        criteria={"items": ">= 3"},
        config=LoopConfig(max_attempts=3, check_interval_seconds=0, state_dir=tmp_path),
    )
    old_loop.save_state({
        "goal": "same goal",
        "attempts": 3,
        "consecutive_failures": 0,
        "terminal_status": "success",
        "last_result": {"items": 3},
        "criteria_report": {"passed": True, "reason": "criteria_checked", "details": {}},
    })

    calls = {"count": 0}

    def task():
        calls["count"] += 1
        return {"items": 5}

    result = loop.run(task, resume=True)

    assert calls["count"] == 1
    assert result.success is True
    assert result.result["items"] == 5


def test_resume_with_changed_custom_checker_semantics_ignores_old_success(tmp_path: Path):
    def make_checker(threshold):
        def checker(result, criteria):
            return {"passed": result.get("items", 0) >= threshold, "reason": "custom_checker", "details": {"threshold": threshold}}
        return checker

    old_loop = GoalLoop(
        goal="same goal",
        criteria={"mode": "custom"},
        checker=make_checker(3),
        config=LoopConfig(max_attempts=3, check_interval_seconds=0, state_dir=tmp_path),
    )
    old_loop.save_state({
        "goal": "same goal",
        "attempts": 3,
        "consecutive_failures": 0,
        "terminal_status": "success",
        "last_result": {"items": 3},
        "criteria_report": {"passed": True, "reason": "custom_checker", "details": {"threshold": 3}},
    })

    new_loop = GoalLoop(
        goal="same goal",
        criteria={"mode": "custom"},
        checker=make_checker(5),
        config=LoopConfig(max_attempts=3, check_interval_seconds=0, state_dir=tmp_path),
    )

    calls = {"count": 0}

    def task():
        calls["count"] += 1
        return {"items": 5}

    result = new_loop.run(task, resume=True)

    assert calls["count"] == 1
    assert result.success is True
    assert result.result["items"] == 5


def test_save_state_uses_atomic_replace(tmp_path: Path, monkeypatch):
    loop = GoalLoop(
        goal="atomic write",
        criteria={"done": True},
        config=LoopConfig(max_attempts=2, check_interval_seconds=0, state_dir=tmp_path),
    )

    calls = []
    import scripts.goal_loop as goal_loop_mod

    real_replace = goal_loop_mod.os.replace

    def tracking_replace(src, dst):
        calls.append((src, dst))
        return real_replace(src, dst)

    monkeypatch.setattr(goal_loop_mod.os, "replace", tracking_replace)
    loop.save_state({"terminal_status": "success", "last_result": {"done": True}})

    assert len(calls) == 1
    assert Path(calls[0][1]) == loop.config.state_path


def _lock_worker(state_dir: str, queue: Queue):
    from scripts.goal_loop import GoalLoop, LoopConfig

    loop = GoalLoop(
        goal="locked goal",
        criteria={"done": True},
        config=LoopConfig(max_attempts=1, check_interval_seconds=0, state_dir=state_dir, lock_timeout_seconds=0.1),
    )
    try:
        loop.run(lambda: {"done": True})
        queue.put("ok")
    except Exception as exc:
        queue.put(type(exc).__name__)


def test_run_uses_file_lock(tmp_path: Path):
    loop = GoalLoop(
        goal="locked goal",
        criteria={"done": True},
        config=LoopConfig(max_attempts=1, check_interval_seconds=0, state_dir=tmp_path, lock_timeout_seconds=1.0),
    )

    queue = Queue()

    def slow_task():
        proc = Process(target=_lock_worker, args=(str(tmp_path), queue))
        proc.start()
        time.sleep(0.3)
        proc.join(timeout=3)
        return {"done": True, "child_result": queue.get(timeout=1)}

    result = loop.run(slow_task)

    assert result.success is True
    assert result.result["child_result"] == "TimeoutError"


def test_result_includes_elapsed_seconds(tmp_path: Path):
    loop = GoalLoop(
        goal="timed goal",
        criteria={"done": True},
        config=LoopConfig(max_attempts=1, check_interval_seconds=0, state_dir=tmp_path),
    )

    result = loop.run(lambda: {"done": True})

    assert result.elapsed_seconds >= 0


def test_cli_status_outputs_state_json(tmp_path: Path):
    loop = GoalLoop(
        goal="cli goal",
        criteria={"done": True},
        config=LoopConfig(max_attempts=1, check_interval_seconds=0, state_dir=tmp_path),
    )
    loop.run(lambda: {"done": True, "items": 2})

    repo_root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.cli", "status", "--state-dir", str(tmp_path)],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )

    assert proc.returncode == 0, proc.stderr
    assert '"goal": "cli goal"' in proc.stdout
    assert '"terminal_status": "success"' in proc.stdout
    assert '"criteria_signature":' in proc.stdout


def test_resume_with_invalid_timestamp_strings_starts_fresh(tmp_path: Path):
    loop = GoalLoop(
        goal="timestamp goal",
        criteria={"done": True},
        config=LoopConfig(max_attempts=2, check_interval_seconds=0, state_dir=tmp_path),
    )
    loop.save_state({
        "goal": "timestamp goal",
        "started_at": "not-a-time",
        "ended_at": "still-not-a-time",
        "terminal_status": None,
    })

    result = loop.run(lambda: {"done": True}, resume=True)

    assert result.success is True
    assert result.started_at is not None

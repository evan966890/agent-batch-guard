from __future__ import annotations

import json
import hashlib
import inspect
import os
import re
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import fcntl


@dataclass
class LoopConfig:
    max_attempts: int = 20
    check_interval_seconds: float = 5.0
    max_consecutive_failures: int = 5
    state_dir: Path | str = Path(".agent-batch-guard")
    state_filename: str = "goal-loop-state.json"
    lock_filename: str = "goal-loop-state.lock"
    lock_timeout_seconds: float = 10.0

    @property
    def state_path(self) -> Path:
        state_dir = Path(self.state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        return state_dir / self.state_filename

    @property
    def lock_path(self) -> Path:
        state_dir = Path(self.state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        return state_dir / self.lock_filename


@dataclass
class LoopResult:
    success: bool
    status: str
    attempts: int
    goal: str
    result: Any
    criteria_report: dict[str, Any]
    elapsed_seconds: float
    started_at: str | None
    ended_at: str | None


class CriteriaEvaluator:
    def __init__(self, criteria: dict[str, Any], checker: Callable[[Any, dict[str, Any]], dict[str, Any] | bool] | None = None):
        self.criteria = criteria
        self.checker = checker
        self.last_report: dict[str, Any] = {"passed": False, "reason": "not_checked", "details": {}}

    def _parse_numeric(self, expression: str) -> tuple[str, float] | None:
        m = re.match(r"^\s*(>=|<=|>|<|==?)\s*(-?[0-9]+(?:\.[0-9]+)?)\s*$", expression)
        if not m:
            return None
        return m.group(1), float(m.group(2))

    def _compare_numeric(self, actual: Any, expected: str) -> bool:
        parsed = self._parse_numeric(expected)
        if not parsed:
            return False
        op, target = parsed
        actual_num = float(actual)
        if op == ">":
            return actual_num > target
        if op == ">=":
            return actual_num >= target
        if op == "<":
            return actual_num < target
        if op == "<=":
            return actual_num <= target
        return actual_num == target

    def check(self, result: Any) -> bool:
        if self.checker is not None:
            custom = self.checker(result, self.criteria)
            if isinstance(custom, bool):
                self.last_report = {"passed": custom, "reason": "custom_checker", "details": {}}
                return custom
            if isinstance(custom, dict):
                passed_value = custom.get("passed", False)
                if not isinstance(passed_value, bool):
                    raise TypeError("custom checker dict must contain boolean 'passed'")
                details = custom.get("details", {})
                if not isinstance(details, dict):
                    details = {}
                self.last_report = {
                    "passed": passed_value,
                    "reason": str(custom.get("reason", "custom_checker")),
                    "details": details,
                }
                return passed_value
            raise TypeError("custom checker must return bool or dict")

        if not self.criteria:
            self.last_report = {"passed": True, "reason": "no_criteria", "details": {}}
            return True
        if not isinstance(result, dict):
            self.last_report = {"passed": False, "reason": "non_dict_result", "details": {}}
            return False

        details: dict[str, Any] = {}
        all_passed = True
        for key, expected in self.criteria.items():
            actual = result.get(key)
            passed = False
            if isinstance(expected, str) and expected.strip().startswith((">", "<", "=")):
                try:
                    passed = self._compare_numeric(actual, expected.strip())
                except Exception:
                    passed = False
            else:
                passed = actual == expected
            details[key] = {"expected": expected, "actual": actual, "passed": passed}
            all_passed = all_passed and passed

        self.last_report = {"passed": all_passed, "reason": "criteria_checked", "details": details}
        return all_passed


class GoalLoop:
    def __init__(
        self,
        goal: str,
        criteria: dict[str, Any],
        config: LoopConfig | None = None,
        checker: Callable[[Any, dict[str, Any]], dict[str, Any] | bool] | None = None,
    ):
        self.goal = goal
        self.config = config or LoopConfig()
        self.criteria = CriteriaEvaluator(criteria=criteria, checker=checker)
        self.attempts = 0
        self.consecutive_failures = 0
        self.terminal_status: str | None = None
        self.last_result: Any = None
        self.started_at: datetime | None = None
        self.ended_at: datetime | None = None

    def _utcnow(self) -> datetime:
        return datetime.now(timezone.utc)

    def _isoformat(self, value: datetime | None) -> str | None:
        return value.isoformat() if value is not None else None

    def _elapsed_seconds(self) -> float:
        if self.started_at is None:
            return 0.0
        end = self.ended_at or self._utcnow()
        return max(0.0, (end - self.started_at).total_seconds())

    def _parse_timestamp(self, value: Any) -> datetime | None:
        if not isinstance(value, str):
            return None
        try:
            return datetime.fromisoformat(value)
        except Exception:
            return None

    def _criteria_signature(self) -> str:
        checker = self.criteria.checker
        checker_id = None
        checker_source = None
        checker_defaults = None
        checker_closure = None
        if checker is not None:
            checker_id = f"{getattr(checker, '__module__', '')}:{getattr(checker, '__qualname__', getattr(checker, '__name__', 'checker'))}"
            try:
                checker_source = inspect.getsource(checker)
            except Exception:
                checker_source = None
            checker_defaults = getattr(checker, "__defaults__", None)
            checker_kwdefaults = getattr(checker, "__kwdefaults__", None)
            closure = getattr(checker, "__closure__", None) or ()
            checker_closure = [repr(cell.cell_contents) for cell in closure]
        payload = {
            "criteria": self.criteria.criteria,
            "checker": checker_id,
            "checker_source": checker_source,
            "checker_defaults": checker_defaults,
            "checker_kwdefaults": checker_kwdefaults if checker is not None else None,
            "checker_closure": checker_closure,
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _default_state(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "criteria_signature": self._criteria_signature(),
            "attempts": 0,
            "consecutive_failures": 0,
            "terminal_status": None,
            "last_result": None,
            "criteria_report": {"passed": False, "reason": "not_checked", "details": {}},
            "started_at": None,
            "ended_at": None,
            "elapsed_seconds": 0.0,
        }

    def load_state(self) -> dict[str, Any]:
        path = self.config.state_path
        if not path.exists():
            return self._default_state()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return self._default_state()
        if not isinstance(raw, dict):
            return self._default_state()
        state = self._default_state()
        state.update(raw)
        if state.get("goal") != self.goal:
            return self._default_state()
        if state.get("criteria_signature") != self._criteria_signature():
            return self._default_state()
        try:
            state["attempts"] = int(state.get("attempts", 0))
            state["consecutive_failures"] = int(state.get("consecutive_failures", 0))
        except Exception:
            return self._default_state()
        criteria_report = state.get("criteria_report")
        if not isinstance(criteria_report, dict):
            state["criteria_report"] = self._default_state()["criteria_report"]
        else:
            state["criteria_report"] = {
                "passed": bool(criteria_report.get("passed", False)) if isinstance(criteria_report.get("passed", False), bool) else False,
                "reason": str(criteria_report.get("reason", "not_checked")),
                "details": criteria_report.get("details", {}) if isinstance(criteria_report.get("details", {}), dict) else {},
            }
        terminal_status = state.get("terminal_status")
        if terminal_status is not None and not isinstance(terminal_status, str):
            state["terminal_status"] = None
        for key in ("started_at", "ended_at"):
            if state.get(key) is not None and not isinstance(state.get(key), str):
                state[key] = None
        try:
            state["elapsed_seconds"] = float(state.get("elapsed_seconds", 0.0))
        except Exception:
            state["elapsed_seconds"] = 0.0
        return state

    def _atomic_write_text(self, path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, path)
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except FileNotFoundError:
                pass

    @contextmanager
    def _file_lock(self):
        self.config.lock_path.parent.mkdir(parents=True, exist_ok=True)
        start = time.monotonic()
        with open(self.config.lock_path, "a+", encoding="utf-8") as lock_file:
            while True:
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() - start >= self.config.lock_timeout_seconds:
                        raise TimeoutError(f"Timed out acquiring lock: {self.config.lock_path}")
                    time.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def save_state(self, state: dict[str, Any]) -> None:
        normalized = self._default_state()
        if isinstance(state, dict):
            normalized.update(state)
        normalized["goal"] = self.goal if normalized.get("goal") is None else normalized.get("goal")
        if normalized.get("goal") == self.goal:
            normalized["criteria_signature"] = self._criteria_signature()
        self._atomic_write_text(self.config.state_path, json.dumps(normalized, ensure_ascii=False, indent=2))

    def _snapshot(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "criteria_signature": self._criteria_signature(),
            "attempts": self.attempts,
            "consecutive_failures": self.consecutive_failures,
            "terminal_status": self.terminal_status,
            "last_result": self.last_result,
            "criteria_report": self.criteria.last_report,
            "started_at": self._isoformat(self.started_at),
            "ended_at": self._isoformat(self.ended_at),
            "elapsed_seconds": self._elapsed_seconds(),
        }

    def _result(self, success: bool, status: str) -> LoopResult:
        return LoopResult(
            success=success,
            status=status,
            attempts=self.attempts,
            goal=self.goal,
            result=self.last_result,
            criteria_report=self.criteria.last_report,
            elapsed_seconds=self._elapsed_seconds(),
            started_at=self._isoformat(self.started_at),
            ended_at=self._isoformat(self.ended_at),
        )

    def run(self, task: Callable[[], Any], *, resume: bool = False) -> LoopResult:
        with self._file_lock():
            if resume:
                state = self.load_state()
                self.attempts = state["attempts"]
                self.consecutive_failures = state["consecutive_failures"]
                self.terminal_status = state.get("terminal_status")
                self.last_result = state.get("last_result")
                self.criteria.last_report = state.get("criteria_report", self.criteria.last_report)
                started_at = state.get("started_at")
                ended_at = state.get("ended_at")
                self.started_at = self._parse_timestamp(started_at)
                self.ended_at = self._parse_timestamp(ended_at)
                if self.terminal_status == "success":
                    return self._result(True, "success")
                if self.terminal_status in {"max_attempts_reached", "circuit_breaker_tripped"}:
                    return self._result(False, self.terminal_status)
                if self.started_at is None:
                    self.started_at = self._utcnow()
            else:
                self.attempts = 0
                self.consecutive_failures = 0
                self.terminal_status = None
                self.last_result = None
                self.criteria.last_report = {"passed": False, "reason": "not_checked", "details": {}}
                self.started_at = self._utcnow()
                self.ended_at = None
                self.save_state(self._snapshot())

            while self.attempts < self.config.max_attempts:
                self.attempts += 1
                try:
                    self.last_result = task()
                    passed = self.criteria.check(self.last_result)
                    if passed:
                        self.consecutive_failures = 0
                        self.terminal_status = "success"
                        self.ended_at = self._utcnow()
                        self.save_state(self._snapshot())
                        return self._result(True, "success")
                    self.consecutive_failures = 0
                except Exception as exc:
                    self.last_result = {"error": str(exc)}
                    self.criteria.last_report = {
                        "passed": False,
                        "reason": "task_exception",
                        "details": {"error": str(exc)},
                    }
                    self.consecutive_failures += 1
                    if self.consecutive_failures >= self.config.max_consecutive_failures:
                        self.terminal_status = "circuit_breaker_tripped"
                        self.ended_at = self._utcnow()
                        self.save_state(self._snapshot())
                        return self._result(False, "circuit_breaker_tripped")

                self.save_state(self._snapshot())
                if self.attempts >= self.config.max_attempts:
                    break
                if self.config.check_interval_seconds > 0:
                    time.sleep(self.config.check_interval_seconds)

            self.terminal_status = "max_attempts_reached"
            self.ended_at = self._utcnow()
            self.save_state(self._snapshot())
            return self._result(False, "max_attempts_reached")


def result_to_dict(result: LoopResult) -> dict[str, Any]:
    return asdict(result)

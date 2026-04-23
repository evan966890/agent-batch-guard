# Changelog

## [1.1.0] - 2026-04-23

### Added
- Added reusable `GoalLoop` helper for long-running tasks
- Added `scripts/cli.py` status command for reading persisted state
- Added template runner `templates/long_task_runner.py`
- Added reference doc `references/long-task-execution-model.md`
- Added project packaging baseline via `pyproject.toml`
- Added `.gitignore` for generated state and cache files
- Added telemetry fields: `elapsed_seconds`, `started_at`, `ended_at`
- Added atomic state writes via temp file + `os.replace`
- Added file locking via `fcntl.flock`
- Added criteria signature validation for safe resume

### Changed
- Upgraded the skill from guideline-only to guideline + executable helper
- Tightened `resume=True` semantics to avoid rerunning terminal states
- Hardened custom checker validation and stale-state invalidation
- Expanded README and SKILL with usage, state model, and stability notes

### Fixed
- Fixed resume incorrectly rerunning completed tasks
- Fixed stale success reuse when `goal` changed
- Fixed stale success reuse when `criteria` changed
- Fixed stale success reuse when custom checker semantics changed
- Fixed crashes on invalid JSON / invalid state shape during resume
- Fixed crashes on invalid timestamp strings during resume

### Verified
- 21 pytest cases passing
- Template runner executes successfully
- CLI status command returns persisted JSON state
- Lock contention behavior verified

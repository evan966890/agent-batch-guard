#!/usr/bin/env python3
"""Example long-task runner using agent-batch-guard's GoalLoop helper."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.goal_loop import GoalLoop, LoopConfig, result_to_dict

STATE_DIR = Path("data/batch_state")
OUTPUT_DIR = Path("data/batch_output")
PROGRESS_FILE = OUTPUT_DIR / "items.json"


def load_items() -> list[dict]:
    if PROGRESS_FILE.exists():
        return json.loads(PROGRESS_FILE.read_text(encoding="utf-8"))
    return []


def save_items(items: list[dict]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    PROGRESS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def collect_one_batch() -> dict:
    items = load_items()
    next_id = len(items) + 1
    items.append({"id": next_id, "value": f"item-{next_id}"})
    save_items(items)
    return {
        "done": len(items) >= 3,
        "items": len(items),
        "output_file": str(PROGRESS_FILE),
    }


if __name__ == "__main__":
    loop = GoalLoop(
        goal="Collect three batches and persist results to disk",
        criteria={"done": True},
        config=LoopConfig(
            max_attempts=5,
            check_interval_seconds=0,
            max_consecutive_failures=2,
            state_dir=STATE_DIR,
        ),
    )
    result = loop.run(collect_one_batch, resume=True)
    print(json.dumps(result_to_dict(result), ensure_ascii=False, indent=2))

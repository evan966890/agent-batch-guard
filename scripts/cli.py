from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.goal_loop import GoalLoop, LoopConfig


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="agent-batch-guard helper CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    status = sub.add_parser("status", help="Print persisted goal-loop state as JSON")
    status.add_argument("--state-dir", required=True, help="Directory containing goal-loop state")
    status.add_argument("--state-file", default="goal-loop-state.json", help="State filename")
    status.add_argument("--goal", default="cli-inspect", help="Goal label used for default-state fallback")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "status":
        loop = GoalLoop(
            goal=args.goal,
            criteria={},
            config=LoopConfig(state_dir=Path(args.state_dir), state_filename=args.state_file),
        )
        raw_path = loop.config.state_path
        if raw_path.exists():
            try:
                raw = json.loads(raw_path.read_text(encoding="utf-8"))
            except Exception:
                raw = {"error": "invalid_state_json", "state_path": str(raw_path)}
        else:
            raw = {"error": "state_not_found", "state_path": str(raw_path)}
        print(json.dumps(raw, ensure_ascii=False, indent=2))
        return 0

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

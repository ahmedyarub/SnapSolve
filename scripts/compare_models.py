"""Replay a session's prompts against several models and write an HTML report.

    .venv\\Scripts\\python scripts/compare_models.py <session-id>
    .venv\\Scripts\\python scripts/compare_models.py <session-id> \\
        --model claude-code:claude-opus-5-5 --model google-genai:gemini-4-carbon

Without --model it compares Claude Opus 5.5 and Claude Sonnet 5.5 (claude-code
engine, Claude subscription). The report is saved in
sessions/<id>/comparisons/ and its path printed. See core/model_compare.py.
"""

import argparse
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import load_config
from core import model_compare


def main(argv: list[str] | None = None) -> int:
    assert __doc__ is not None  # the module docstring above
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("session_id")
    parser.add_argument(
        "--model",
        action="append",
        help="engine:model to compare (repeat); default: Claude Opus vs Sonnet",
    )
    parser.add_argument("--limit", type=int, help="only the first N prompts")
    args = parser.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    slots: list[str] = args.model or list(model_compare.DEFAULT_SLOTS)
    rows = model_compare.replay(
        args.session_id,
        slots,
        load_config(),
        limit=args.limit,
        on_progress=lambda done, total: print(f"{done}/{total} prompts", flush=True),
    )
    for slot, s in model_compare.summary(rows, slots).items():
        print(
            f"{slot}: {s['answered']} answered, {s['failed']} failed, "
            f"{s['mean_seconds']:.1f} s, {s['mean_chars']:.0f} chars on average"
        )
    print(model_compare.write_report(args.session_id, slots, rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Compare a pip resolution report with requirements.lock.

The weekly dependency-drift workflow asks pip what an upgrade would install
(``pip install --dry-run --report``, see .github/workflows/dependency-drift.yml)
and runs this to list what changed against the lock, as Markdown:

    python scripts/dependency_drift.py report.json > drift.md

Exit code 0 always: newer versions are news, not failures. A resolution that
fails (conflicting pins) is caught by the workflow from pip's own exit code.
"""

import json
import re
import sys
from pathlib import Path

LOCK = Path(__file__).resolve().parent.parent / "requirements.lock"


def _normalize(name: str) -> str:
    """PEP 503 name: lowercase, runs of -_. become a single dash."""
    return re.sub(r"[-_.]+", "-", name).lower()


def read_lock(text: str) -> dict[str, str]:
    """``name -> version`` for every ``name==version`` line of a lock file."""
    pins = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if "==" in line:
            name, version = line.split("==", 1)
            pins[_normalize(name.split("[", 1)[0])] = version.split(";", 1)[0].strip()
    return pins


def read_report(report: dict) -> dict[str, str]:
    """``name -> version`` that pip would install, from its JSON report."""
    return {
        _normalize(item["metadata"]["name"]): item["metadata"]["version"]
        for item in report.get("install", [])
    }


def compare(locked: dict[str, str], resolved: dict[str, str]) -> dict[str, list]:
    """Upgrades, new packages and packages the resolution no longer needs."""
    return {
        "changed": sorted(
            (name, locked[name], resolved[name])
            for name in locked.keys() & resolved.keys()
            if locked[name] != resolved[name]
        ),
        "added": sorted(
            (name, resolved[name]) for name in resolved.keys() - locked.keys()
        ),
        "removed": sorted(
            (name, locked[name]) for name in locked.keys() - resolved.keys()
        ),
    }


def to_markdown(diff: dict[str, list]) -> str:
    if not any(diff.values()):
        return "The upgrade resolves to exactly the locked versions.\n"
    lines = []
    if diff["changed"]:
        lines += [
            "### Newer versions",
            "",
            "| Package | Locked | Resolved |",
            "|---|---|---|",
        ]
        lines += [f"| {n} | {old} | {new} |" for n, old, new in diff["changed"]]
        lines.append("")
    if diff["added"]:
        lines += ["### New dependencies", ""]
        lines += [f"- {n} {v}" for n, v in diff["added"]]
        lines.append("")
    if diff["removed"]:
        lines += ["### No longer needed (or GPU-only, left out of the dry run)", ""]
        lines += [f"- {n} {v}" for n, v in diff["removed"]]
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    report = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    diff = compare(read_lock(LOCK.read_text(encoding="utf-8")), read_report(report))
    sys.stdout.write(to_markdown(diff))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

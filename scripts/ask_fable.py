"""
Consult the Fable advisor during the build (dev-time only).

    python scripts/ask_fable.py --phase phase0 --topic audit-review \
        --context-file docs/audit.md --question "What gaps and risks do you see?"

Writes docs/advisor/<phase>-<topic>.md. If the advisor is unavailable the file is still
written, saying so, and the script exits 0: the advisor must never block progress.
The "Decision" section is filled in by the engineer afterwards.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.advisor.fable_client import AdvisorUnavailable, FableAdvisor  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", required=True)
    ap.add_argument("--topic", required=True)
    ap.add_argument("--context-file", action="append", default=[])
    ap.add_argument("--question", required=True)
    ap.add_argument("--out-dir", default="docs/advisor")
    args = ap.parse_args()

    context = ""
    for path in args.context_file:
        p = Path(path)
        if p.name.startswith(".env"):
            print(f"refusing to send {p} to the advisor", file=sys.stderr)
            return 2
        context += f"\n\n### {p}\n" + p.read_text(encoding="utf-8")

    advisor = FableAdvisor()
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        resp = advisor.ask(args.topic, args.question, context)
        body = f"**Model:** `{resp.model}`  \n**Status:** answered\n\n## Advice\n\n{resp.text}\n"
        status = "answered"
    except AdvisorUnavailable as e:
        body = f"**Model:** `{advisor.model}`  \n**Status:** advisor unavailable ({e})\n"
        status = "unavailable"

    out = Path(args.out_dir) / f"{args.phase}-{args.topic}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        f"# Advisor: {args.phase} / {args.topic}\n\n**Asked:** {ts}  \n"
        f"**Question:** {args.question}  \n**Context files:** {', '.join(args.context_file) or 'none'}  \n"
        f"{body}\n## Decision\n\n_To be filled in by the engineer: adopted / adapted / rejected, and why._\n",
        encoding="utf-8",
    )
    print(f"[{status}] wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

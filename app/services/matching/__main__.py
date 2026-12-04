"""CLI: run one matching pass against the configured database.

Usage:
    python -m app.services.matching --email aina@student.demo
    python -m app.services.matching --student-id usr_... --force-refresh
"""

from __future__ import annotations

import argparse
import json
import sys

from app.db import SessionLocal
from app.runtime import run_async
from app.services.matching.service import run_match


async def _main(args: argparse.Namespace) -> int:
    """Run one matching pass and print the JSON result."""
    async with SessionLocal() as session:
        result = await run_match(
            session,
            student_id=args.student_id,
            email=args.email,
            force_refresh=args.force_refresh,
        )
    print(json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False))
    return 0 if result.status in ("complete", "needs_input", "no_match") else 1


def main() -> None:
    """Run the script entry point."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Run the RentAja matching agent once.")
    parser.add_argument("--email", default="aina@student.demo", help="student email")
    parser.add_argument("--student-id", default=None, help="student user id (overrides --email)")
    parser.add_argument("--force-refresh", action="store_true", help="ignore any cached run")
    args = parser.parse_args()
    try:
        sys.exit(run_async(_main(args)))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()

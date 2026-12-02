"""Fail when a done campaign job has no reference bound to its audio.

Art tracks and interactive renders are outside the contract. A bound
unavailable marker counts as present: it forces a full manual review and
is tied to the current SHA and revision. A hypothesis from another SHA or
revision is a failure.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import Job, SessionLocal
from reference_hypothesis import done_reference_gap


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id", default="")
    args = parser.parse_args(argv)
    db = SessionLocal()
    try:
        query = db.query(Job).filter(Job.status == "done")
        if args.job_id:
            query = query.filter(Job.job_id == args.job_id)
        failures = []
        for job in query.yield_per(200):
            reason = done_reference_gap(job)
            if reason:
                failures.append((job.job_id, reason))
        for job_id, reason in failures:
            print(f"{job_id}\t{reason}")
        return 1 if failures else 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())

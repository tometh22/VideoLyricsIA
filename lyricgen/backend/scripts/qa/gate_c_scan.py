"""Scan an already-rendered MP4 with Gate C, or run the synthetic self-test.

This command never starts a lyric render. ``--video`` must already exist.
``--self-test`` uses drawn frames and does not need ffmpeg, a database, or media.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from quality_gate_c import run_gate_c, self_test  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic Gate C scan of an existing MP4")
    parser.add_argument("--video", help="Path to an already-rendered MP4")
    parser.add_argument("--segments", help="JSON file of approved segments")
    parser.add_argument("--windows", help="Optional JSON file of flagged windows")
    parser.add_argument("--job-id", default="")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.self_test:
            report = self_test()
        else:
            if not args.video or not args.segments:
                parser.error("--video and --segments are required unless --self-test is set")
            if not os.path.isfile(args.video):
                print(json.dumps({
                    "schema": "genly.quality_gate.v1",
                    "state": "NOT_EVALUATED",
                    "reason_code": "asset_missing",
                }, ensure_ascii=False))
                return 2
            segments = json.loads(Path(args.segments).read_text(encoding="utf-8"))
            windows = json.loads(Path(args.windows).read_text(encoding="utf-8")) if args.windows else []
            report = run_gate_c(
                video_path=args.video,
                segments=segments,
                flagged_windows=windows,
                job_id=args.job_id,
                ocr_callback=None,
            )
    except (OSError, ValueError, AssertionError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "state": "ERROR", "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.self_test:
        return 0
    return 0 if report.get("state") != "ERROR" else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Import one operator draft through the audio-bound reference helper.

Dry-run by default. ``--apply`` writes the job, the editor document and the
``job.operator_draft_imported`` audit. Do not insert this shape with SQL:
a copied ``transcription_quality`` without ``reference_hypothesis`` blocks
campaign approval.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import Job, SessionLocal
from operator_draft_import import import_operator_draft


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload", required=True, help="JSON file with the draft")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    payload = json.loads(Path(args.payload).read_text())
    db = SessionLocal()
    try:
        parent = None
        parent_id = payload.get("parent_job_id")
        if parent_id:
            parent = db.query(Job).filter(Job.job_id == parent_id).one()
        if not args.apply:
            print(json.dumps({
                "dry_run": True,
                "parent_job_id": parent_id,
                "audio_sha256": payload.get("audio_sha256"),
                "audio_revision": payload.get("audio_revision"),
                "source": payload.get("source") or "external_import",
            }, ensure_ascii=False))
            return 0
        job = import_operator_draft(
            db,
            actor_user_id=payload.get("actor_user_id"),
            user_id=int(payload["user_id"]),
            tenant_id=str(payload["tenant_id"]),
            artist=str(payload.get("artist") or ""),
            song_title=str(payload.get("song_title") or ""),
            filename=str(payload.get("filename") or "audio.bin"),
            segments=list(payload.get("segments") or []),
            audio_sha256=str(payload.get("audio_sha256") or ""),
            audio_revision=int(payload.get("audio_revision") or 0),
            input_r2_key=payload.get("input_r2_key"),
            input_audio_etag=payload.get("input_audio_etag"),
            campaign_id=payload.get("campaign_id"),
            campaign_item_id=payload.get("campaign_item_id"),
            parent_job=parent,
            copied_quality=payload.get("copied_quality"),
            source=str(payload.get("source") or "external_import"),
            workload_class=str(payload.get("workload_class") or "batch"),
            commit=True,
        )
        hypothesis = (job.transcription_quality or {}).get("reference_hypothesis") or {}
        print(json.dumps({
            "job_id": job.job_id,
            "audio_sha256": job.input_audio_sha256,
            "audio_revision": int(job.audio_revision or 0),
            "availability": hypothesis.get("availability"),
            "manual_full_review_required": bool(
                (job.transcription_quality or {}).get("manual_full_review_required")
            ),
        }, ensure_ascii=False))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())

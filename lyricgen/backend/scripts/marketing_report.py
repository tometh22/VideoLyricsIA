"""Aggregate completed UTC days. Optional CRM CSV columns: lead_id,stage (qualified/pilot)."""
import argparse
import csv
from collections import Counter
from datetime import date, timedelta
import json
import os

import psycopg2


def report(connection, end, days, stages=None):
    start = end - timedelta(days=days)
    with connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SET LOCAL statement_timeout = '10s'")
        cursor.execute("""
            SELECT DISTINCT ON (a.user_id)
              a.user_id, a.detail->>'entry_page', a.detail->>'language', a.detail->>'source',
              EXISTS(SELECT 1 FROM jobs j WHERE j.user_id=a.user_id
                       AND j.created_at>=a.created_at AND j.created_at<%s
                       AND j.campaign_id IS NULL AND j.workload_class='interactive'
                       AND j.status NOT LIKE 'bg_preview%%' AND j.status <> 'awaiting_upload')
            FROM audit_log a WHERE a.action='auth.register'
              AND a.created_at >= %s AND a.created_at < %s
            ORDER BY a.user_id,a.created_at
        """, (end, start, end))
        groups = {}
        def count(product, entry, lang, source, metric):
            key = (product, entry or "unknown", lang or "unknown", source or "unknown")
            groups.setdefault(key, Counter())[metric] += 1

        for _, entry, lang, source, active in cursor:
            count("Platform", entry, lang, source, "registrations")
            if active:
                count("Platform", entry, lang, source, "activated")
        # to_jsonb makes the same read-only report usable on pre-migration snapshots.
        cursor.execute("""
            SELECT id, to_jsonb(l)->>'entry_page', to_jsonb(l)->>'language',
                   to_jsonb(l)->>'source', to_jsonb(l)->>'modality'
            FROM sales_leads l WHERE created_at >= %s AND created_at < %s
        """, (start, end))
        for lead_id, entry, lang, source, modality in cursor:
            product = {"platform":"Platform", "studio":"Studio"}.get(modality, "Unclassified")
            count(product, entry, lang, source, "received")
            if stages is not None:
                if stages.get(lead_id) in {"qualified", "pilot"}:
                    count(product, entry, lang, source, "qualified")
                if stages.get(lead_id) == "pilot":
                    count(product, entry, lang, source, "pilots")
        cursor.execute("SELECT to_regclass('marketing_counts')")
        interactions = []
        if cursor.fetchone()[0]:
            cursor.execute("""
                SELECT page, source, action, sum(total) FROM marketing_counts
                WHERE day >= %s AND day < %s GROUP BY page, source, action ORDER BY 1,2,3
            """, (start, end))
            interactions = [dict(page=p, source=s, action=a, total=int(n)) for p,s,a,n in cursor]
    return {"interactions": interactions, "start_utc": str(start), "end_utc_exclusive": str(end),
            "crm_reconciled": stages is not None, "groups": [
                dict(product=k[0], entry_page=k[1], language=k[2], source=k[3], **v)
                for k,v in sorted(groups.items())]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end", type=date.fromisoformat, default=date.today())
    parser.add_argument("--days", type=int, default=28)
    parser.add_argument("--crm", type=argparse.FileType("r"))
    args = parser.parse_args()
    stages = None if args.crm is None else {int(r["lead_id"]): r["stage"] for r in csv.DictReader(args.crm)}
    with psycopg2.connect(os.environ["DATABASE_URL"], connect_timeout=5,
                          options="-c timezone=UTC") as db:
        print(json.dumps(report(db,args.end,args.days,stages),indent=2))

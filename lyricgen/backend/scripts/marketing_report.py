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
        groups = {}
        def count(product, entry, lang, source, metric):
            key = (product, entry or "unknown", lang or "unknown", source or "unknown")
            groups.setdefault(key, Counter())[metric] += 1

        cursor.execute("""
            SELECT DISTINCT ON (user_id) detail->>'entry_page', detail->>'language', detail->>'source', user_id
              FROM audit_log WHERE action='auth.register' AND created_at >= %s AND created_at < %s
             ORDER BY user_id, created_at
        """, (start, end))
        for entry, lang, source, _ in cursor:
            count("Platform", entry, lang, source, "registrations")
        cursor.execute("SELECT to_regclass('platform_activations')")
        if cursor.fetchone()[0]:
            activation_source = "SELECT user_id, activated_at FROM platform_activations"
        else:
            activation_source = """
                SELECT user_id, min(created_at) AS activated_at FROM jobs
                WHERE campaign_id IS NULL AND workload_class='interactive' AND status IN
                ('queued','processing','transcribing','transcribing_queued','transcribed_pending',
                 'transcribed','done','completed') GROUP BY user_id
            """
        cursor.execute(f"""
            SELECT a.detail->>'entry_page', a.detail->>'language', a.detail->>'source'
            FROM ({activation_source}) first_project
            JOIN LATERAL (SELECT detail FROM audit_log
                WHERE action='auth.register' AND user_id=first_project.user_id
                AND created_at<=first_project.activated_at ORDER BY created_at LIMIT 1) a ON true
            WHERE first_project.activated_at >= %s AND first_project.activated_at < %s
        """, (start, end))
        for entry, lang, source in cursor:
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

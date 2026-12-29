"""Decide if a staging /health/ready payload is the release under test.

/health/deploy is rollout-safe on purpose: it returns HTTP 200 and the new
API SHA while workers still run the previous release. A smoke that starts
at that moment renders with the old code and can go green without seeing
the change. /health/ready is the strict gate. The conditions match
campaign_access_smoke: staging env, exact release, fleet release match and
fleet runtime-token match.
"""
from __future__ import annotations

import argparse
import json
import sys


def release_ready(payload: dict, expected: str, http_status: int) -> bool:
    if http_status != 200 or not isinstance(payload, dict):
        return False
    gates = payload.get("quality_gates") or {}
    reasons = payload.get("degraded_reasons") or []
    return (
        payload.get("env") == "staging"
        and payload.get("release") == expected
        and payload.get("fleet_release_match") is True
        and gates.get("fleet_runtime_token_match") is True
        and "fleet_runtime_token_mismatch" not in reasons
    )


def describe(payload: dict) -> str:
    gates = payload.get("quality_gates") or {}
    return (
        f"release={payload.get('release') or '-'} "
        f"fleet_release_match={payload.get('fleet_release_match')} "
        f"runtime_token_match={gates.get('fleet_runtime_token_match')}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--http-status", required=True)
    args = parser.parse_args(argv)
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
        status = int(args.http_status)
    except (ValueError, TypeError):
        print("respuesta no JSON")
        return 1
    if not isinstance(payload, dict):
        print("respuesta no es un objeto")
        return 1
    print(describe(payload))
    return 0 if release_ready(payload, args.expected, status) else 1


if __name__ == "__main__":
    sys.exit(main())

"""The post-deploy wait must not treat an API-only rollout as ready."""
import json
import subprocess
import sys
from pathlib import Path

from scripts.preflight.staging_release_ready import release_ready

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/preflight/staging_release_ready.py"
SHA = "abc123"


def _payload(**overrides):
    body = {
        "env": "staging",
        "release": SHA,
        "fleet_release_match": True,
        "quality_gates": {"fleet_runtime_token_match": True},
        "degraded_reasons": ["quality_calibration_unavailable"],
    }
    body.update(overrides)
    return body


def test_ready_requires_fleet_identity_not_just_the_api_sha():
    assert release_ready(_payload(), SHA, 200)
    assert not release_ready(_payload(fleet_release_match=False), SHA, 200)
    assert not release_ready(
        _payload(quality_gates={"fleet_runtime_token_match": False}), SHA, 200,
    )
    assert not release_ready(
        _payload(degraded_reasons=["fleet_runtime_token_mismatch"]), SHA, 200,
    )


def test_ready_rejects_other_env_release_and_http_status():
    assert not release_ready(_payload(env="production"), SHA, 200)
    assert not release_ready(_payload(release="other"), SHA, 200)
    assert not release_ready(_payload(), SHA, 503)
    assert not release_ready("no-es-objeto", SHA, 200)


def test_cli_exits_nonzero_when_the_fleet_is_behind():
    body = json.dumps(_payload(fleet_release_match=False))
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--expected", SHA, "--http-status", "200"],
        input=body, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert "fleet_release_match=False" in result.stdout

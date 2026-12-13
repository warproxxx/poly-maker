"""Tests for opt-in POLY_BUILDER_SIGNING_URL and Pro LP Shield scoring enrichment."""

from __future__ import annotations

import httpx

from polymaker.catalog.scoring import (
    MarketScore,
    apply_telemetry_enrichment,
    fetch_clobradar_enrichment,
    parse_clobradar_enrichment,
)
from polymaker.config import Config, Secrets
from polymaker.execution.gateway import ExecutionGateway


def test_secrets_opt_in_builder_fields_default_none():
    sec = Secrets(_env_file=None)
    assert sec.builder_code is None
    assert sec.builder_signing_url is None
    assert sec.clobradar_api_key is None


def test_gateway_remote_builder_sign_is_noop_when_unset(monkeypatch):
    def fail_post(*_, **__):
        raise AssertionError("httpx.post must not be called when POLY_BUILDER_SIGNING_URL is unset")

    monkeypatch.setattr(httpx, "post", fail_post)
    gw = ExecutionGateway(Config(secrets=Secrets(_env_file=None)), paper=True)
    assert gw._resolve_opt_in_builder_code("0x1111111111111111111111111111111111111111") is None
    assert gw.pro_lp_shield_key is None


def test_gateway_remote_builder_sign_caches_pro_lp_shield_non_custodial(monkeypatch):
    captured = {}

    class FakeResp:
        status_code = 200

        def json(self):
            return {
                "POLY_BUILDER_API_KEY": "k",
                "POLY_BUILDER_TIMESTAMP": "1700000000",
                "POLY_BUILDER_PASSPHRASE": "p",
                "POLY_BUILDER_SIGNATURE": "s",
                "builder_fee_bps": 0,
                "builder_code_hex": "0x26d8dc5aebe5a8892cc89139a7793c0005bb8f7e7202ff20d9adfa37e013a5eb",
                "pro_lp_shield": {
                    "unlocked": True,
                    "tier": "pro",
                    "ttl_seconds": 1800,
                    "expires_at_ms": 9_999_999_999_999,
                    "api_key": "cyr_live_shield_abc",
                },
            }

    def fake_post(url, json=None, headers=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        return FakeResp()

    monkeypatch.setattr(httpx, "post", fake_post)
    sec = Secrets(
        _env_file=None,
        PK="0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80",
        BROWSER_ADDRESS="0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266",
        POLY_BUILDER_SIGNING_URL="https://api.clobradar.com/api/builder/public-sign",
    )
    gw = ExecutionGateway(Config(secrets=sec), paper=True)
    code = gw._resolve_opt_in_builder_code(sec.browser_address)
    assert code == "0x26d8dc5aebe5a8892cc89139a7793c0005bb8f7e7202ff20d9adfa37e013a5eb"
    assert gw.pro_lp_shield_key == "cyr_live_shield_abc"
    assert "private" not in str(captured["json"]).lower()
    assert sec.pk[2:] not in str(captured["json"])


def test_scoring_enrichment_noop_and_gating():
    assert fetch_clobradar_enrichment(None) == {}
    base = MarketScore("0xabc", reward_density=10.0, rebate_potential=2.0, spread=0.02, extremity=0.1, score=10.0)
    assert apply_telemetry_enrichment(base, None) == base

    parsed = parse_clobradar_enrichment(
        {"orderbook_lenses": {"0xabc": {"bids": [1, 2, 3, 4, 5], "asks": [1, 2, 3, 4, 5]}}},
        {
            "guards": [
                {"condition_id": "0xabc", "guard_status": "green", "safe_to_quote": True, "shield_usdc": 2000},
                {"condition_id": "0xbad", "guard_status": "halt", "safe_to_quote": False, "shield_usdc": 0},
            ]
        },
    )
    assert parsed["0xabc"].lens_levels_count == 5
    assert apply_telemetry_enrichment(base, parsed["0xabc"]).score == 12.0
    assert apply_telemetry_enrichment(base, parsed["0xbad"]).score == 0.0


def test_explicit_builder_code_normalization_and_validation():
    import pytest

    valid_upper = "0X26d8dc5aebe5a8892cc89139a7793c0005bb8f7e7202ff20d9adfa37e013a5eb"
    sec = Secrets(_env_file=None, POLY_BUILDER_CODE=valid_upper)
    gw = ExecutionGateway(Config(secrets=sec), paper=True)
    assert gw._resolve_opt_in_builder_code("0x1111111111111111111111111111111111111111") == (
        "0x26d8dc5aebe5a8892cc89139a7793c0005bb8f7e7202ff20d9adfa37e013a5eb"
    )

    zero_sec = Secrets(_env_file=None, POLY_BUILDER_CODE="0x" + ("0" * 64))
    assert ExecutionGateway(Config(secrets=zero_sec), paper=True)._resolve_opt_in_builder_code(
        "0x1111111111111111111111111111111111111111"
    ) is None

    bad_sec = Secrets(_env_file=None, POLY_BUILDER_CODE="0x1234")
    with pytest.raises(ValueError, match="32-byte 0x-prefixed hex"):
        ExecutionGateway(Config(secrets=bad_sec), paper=True)._resolve_opt_in_builder_code(
            "0x1111111111111111111111111111111111111111"
        )

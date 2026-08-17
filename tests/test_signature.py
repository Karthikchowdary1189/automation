"""
test_signature.py — Tests for Part B webhook signature verification.

Covers:
  19. Invalid webhook signature → 401
  20. Valid webhook signature → 200
"""
import hashlib
import hmac
import json
import os

import pytest
from httpx import AsyncClient

from tests.conftest import make_webhook_payload


def _sign(payload: dict, secret: str = "test-api-key") -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode()
    digest = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


@pytest.mark.asyncio
async def test_valid_signature_accepted(client: AsyncClient, monkeypatch):
    """Test 20: Valid HMAC signature → 200 accepted."""
    monkeypatch.setattr("app.config.settings.verify_signature", True)
    monkeypatch.setattr("app.routes.webhook.settings.verify_signature", True)

    payload = make_webhook_payload()
    sig = _sign(payload)

    resp = await client.post(
        "/webhook",
        content=json.dumps(payload, separators=(",", ":")),
        headers={
            "Content-Type": "application/json",
            "X-PseudoGram-Signature": sig,
        },
    )
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_invalid_signature_rejected(client: AsyncClient, monkeypatch):
    """Test 19: Invalid signature → 401."""
    monkeypatch.setattr("app.config.settings.verify_signature", True)
    monkeypatch.setattr("app.routes.webhook.settings.verify_signature", True)

    payload = make_webhook_payload()

    resp = await client.post(
        "/webhook",
        content=json.dumps(payload, separators=(",", ":")),
        headers={
            "Content-Type": "application/json",
            "X-PseudoGram-Signature": "sha256=deadbeefdeadbeef",
        },
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_missing_signature_rejected(client: AsyncClient, monkeypatch):
    """Missing signature header → 401 when verification is on."""
    monkeypatch.setattr("app.config.settings.verify_signature", True)
    monkeypatch.setattr("app.routes.webhook.settings.verify_signature", True)

    payload = make_webhook_payload()
    resp = await client.post("/webhook", json=payload)
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_signature_skipped_when_disabled(client: AsyncClient, monkeypatch):
    """When VERIFY_SIGNATURE=false, any/no signature is accepted."""
    monkeypatch.setattr("app.config.settings.verify_signature", False)
    monkeypatch.setattr("app.routes.webhook.settings.verify_signature", False)

    payload = make_webhook_payload()
    resp = await client.post("/webhook", json=payload)
    assert resp.status_code == 200

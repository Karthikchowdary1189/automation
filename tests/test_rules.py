"""
test_rules.py — Tests for POST /rules endpoint.

Covers:
  1. Create rule (happy path)
  2. Invalid rule request (missing fields, blank fields)
"""
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_create_rule(client: AsyncClient):
    """Test 1: Create a valid rule — returns 201 with id, keyword, message."""
    resp = await client.post("/rules", json={"keyword": "promo", "dm_message": "Get 20% off!"})
    assert resp.status_code == 201
    data = resp.json()
    assert int(data["rule_id"]) > 0
    assert data["keyword"] == "promo"
    assert data["dm_message"] == "Get 20% off!"


@pytest.mark.asyncio
async def test_create_rule_missing_keyword(client: AsyncClient):
    """Test 2a: Missing keyword → 422."""
    resp = await client.post("/rules", json={"dm_message": "Hello!"})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_create_rule_missing_message(client: AsyncClient):
    """Test 2b: Missing message → 422."""
    resp = await client.post("/rules", json={"keyword": "promo"})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_create_rule_blank_keyword(client: AsyncClient):
    """Test 2c: Blank keyword → 422."""
    resp = await client.post("/rules", json={"keyword": "   ", "dm_message": "Hi"})
    assert resp.status_code in (422, 400)


@pytest.mark.asyncio
async def test_create_multiple_rules(client: AsyncClient):
    """Multiple rules can be created independently."""
    r1 = await client.post("/rules", json={"keyword": "sale", "dm_message": "Sale msg"})
    r2 = await client.post("/rules", json={"keyword": "new", "dm_message": "New msg"})
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["rule_id"] != r2.json()["rule_id"]

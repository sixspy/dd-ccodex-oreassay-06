"""闭批封样闸 — 互斥争用红测（oreassay-06）.

并发争用占位键固定为「闭批封样互斥」。
抢锁败方禁刷绿：不得出现正式样区改态、不得返回成功假绿，争用痕须可复核。
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

import db as dbmod  # noqa: E402
from app import app  # noqa: E402

DB_FILE = ROOT / "data" / "test_feat_lot_closed_race.db"

BAN_LOCK_KEY = "闭批封样互斥"


@pytest.fixture(scope="module")
def client():
    dbmod.DB_PATH = DB_FILE
    if DB_FILE.exists():
        DB_FILE.unlink()
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def _login(client, username="assayer", password="assay123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture()
def closed_slot(client):
    """〈闭批己槽〉：开放批挂草稿样后关批，供互斥争用。"""
    h = _login(client)
    lot = client.post(
        "/api/lots",
        headers=h,
        json={
            "code": f"LOT-TC07R-{uuid.uuid4().hex[:6]}",
            "mine_id": 1,
            "ore_kind": "铜精矿",
            "gross_tonnes": 700.0,
        },
    ).json()
    sample = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-TC07R-{uuid.uuid4().hex[:6]}", "lot_id": lot["id"], "weight_kg": 2.1},
    ).json()
    closed = client.post(f"/api/lots/{lot['id']}/close", headers=h)
    assert closed.status_code == 200, closed.text
    return {"headers": h, "lot": closed.json(), "sample": sample}


@pytest.fixture()
def rival_holds_lock(client, closed_slot):
    """争用双抢：admin 先占住「闭批封样互斥」，assayer 沦为败方。"""
    rival = _login(client, "admin", "admin123")
    r = client.post(
        "/api/locks/acquire",
        headers=rival,
        json={"resource_key": BAN_LOCK_KEY, "reason": f"他席占位 {closed_slot['lot']['code']}"},
    )
    assert r.status_code == 200, r.text
    yield rival
    client.post(
        "/api/locks/release",
        headers=rival,
        json={"resource_key": BAN_LOCK_KEY, "force": True},
    )


def test_winner_shadow_seal_takes_and_releases_mutex(client, closed_slot):
    """胜方影子封样持锁通过，事毕释放，争用痕可复核。"""
    h = closed_slot["headers"]
    sample = closed_slot["sample"]
    r = client.post(f"/api/samples/{sample['id']}/seal", headers=h, params={"intent": "shadow"})
    assert r.status_code == 200, r.text
    traces = client.get(f"/api/locks/traces?resource_key={BAN_LOCK_KEY}", headers=h).json()
    assert any(t["outcome"] == "granted" for t in traces)
    active = client.get("/api/locks/active", headers=h).json()
    assert all(a["resource_key"] != BAN_LOCK_KEY for a in active), "临界区后须释放"


def test_loser_cannot_seal_while_lock_held(client, closed_slot, rival_holds_lock):
    """互斥双抢：败方禁刷绿，正式样区零改，争用痕可复核。"""
    h = closed_slot["headers"]
    sample = closed_slot["sample"]
    r = client.post(f"/api/samples/{sample['id']}/seal", headers=h, params={"intent": "shadow"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "lot_seal_mutex"
    row = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert row["status"] == "draft", "败方零正式改"
    assert row["sealed_at"] is None
    traces = client.get(f"/api/locks/traces?resource_key={BAN_LOCK_KEY}", headers=h).json()
    assert any(t["outcome"] == "contended" for t in traces), "争用痕须可复核"
    assert all(t["resource_key"] == BAN_LOCK_KEY for t in traces)


def test_loser_new_sample_also_contended(client, closed_slot, rival_holds_lock):
    """败方另开样票绕行同样被互斥挡回，样票零增。"""
    h = closed_slot["headers"]
    lot = closed_slot["lot"]
    before = client.get(f"/api/samples?lot_id={lot['id']}", headers=h).json()
    r = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-{uuid.uuid4().hex[:6]}", "lot_id": lot["id"], "weight_kg": 1.9},
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "lot_seal_mutex"
    after = client.get(f"/api/samples?lot_id={lot['id']}", headers=h).json()
    assert len(after) == len(before)


def test_lock_key_constant_reused(client, closed_slot):
    """锁痕键名固定，不另造并存键名。"""
    h = closed_slot["headers"]
    d = client.get("/api/dashboard", headers=h).json()
    assert d["seal_ledger"]["mutex_key"] == BAN_LOCK_KEY


def test_concurrent_double_seal_no_double_success(client, closed_slot):
    """自由双抢：同一样同争封样，至多一方成，活跃影子草案恰一条。"""
    import threading

    h = closed_slot["headers"]
    sample = closed_slot["sample"]
    rival = _login(client, "admin", "admin123")
    barrier = threading.Barrier(2)
    codes: dict[str, int] = {}

    def go(role, headers):
        barrier.wait()
        r = client.post(f"/api/samples/{sample['id']}/seal", headers=headers, params={"intent": "shadow"})
        codes[role] = r.status_code

    threads = [
        threading.Thread(target=go, args=("a", h)),
        threading.Thread(target=go, args=("b", rival)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(1 for c in codes.values() if c == 200) <= 1, codes
    drafts = client.get(
        f"/api/shadow-seals?lot_id={closed_slot['lot']['id']}&status=shadow", headers=h
    ).json()
    assert len(drafts) == 1, "活跃影子草案须唯一"
    formal = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert formal["status"] == "draft" and formal["sealed_at"] is None

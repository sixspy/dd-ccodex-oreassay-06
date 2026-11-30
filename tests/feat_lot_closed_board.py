"""闭批封样闸 — 总览账实红测（oreassay-06）.

失败测乙盯总览把闭批新样当成可封齐套假绿：
闭批矿批的草稿样必须计入「闭批挡样」，不得混入「可封待样」，
矿批态与封样册跨表联检须无「关批后新封」的账实差。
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

DB_FILE = ROOT / "data" / "test_feat_lot_closed_board.db"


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
    """〈闭批己槽〉：开放批挂草稿样后关批，供总览账实联检。"""
    h = _login(client)
    lot = client.post(
        "/api/lots",
        headers=h,
        json={
            "code": f"LOT-TC07B-{uuid.uuid4().hex[:6]}",
            "mine_id": 1,
            "ore_kind": "铜精矿",
            "gross_tonnes": 900.0,
        },
    ).json()
    sample = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-TC07B-{uuid.uuid4().hex[:6]}", "lot_id": lot["id"], "weight_kg": 2.4},
    ).json()
    closed = client.post(f"/api/lots/{lot['id']}/close", headers=h)
    assert closed.status_code == 200, closed.text
    return {"headers": h, "lot": closed.json(), "sample": sample}


def test_dashboard_lists_closed_lot_seal_ban(client, closed_slot):
    h = closed_slot["headers"]
    lot = closed_slot["lot"]
    d = client.get("/api/dashboard", headers=h).json()
    assert d["closed_lots"] >= 1
    bans = {b["lot_code"]: b for b in d["seal_ban"]}
    assert lot["code"] in bans, "关批矿批须进封样禁令册"
    ban = bans[lot["code"]]
    assert ban["closed_at"]
    assert ban["sealable"] is False
    assert ban["draft_samples"] >= 1


def test_dashboard_draft_partition_no_false_green(client, closed_slot):
    h = closed_slot["headers"]
    lot = closed_slot["lot"]
    d = client.get("/api/dashboard", headers=h).json()
    assert d["seal_ready_draft"] + d["seal_blocked_draft"] == d["samples_draft"]
    assert d["seal_blocked_draft"] >= 1
    assert lot["code"] not in d["seal_ready_lots"], "闭批草稿样不得算可封齐套"
    assert lot["code"] in {b["lot_code"] for b in d["seal_ban"]}


def test_dashboard_cross_table_late_seal_exposed(client, closed_slot):
    """矿批态与封样册双写联检：关闭后新封须显式暴露，供修补复核。"""
    h = _login(client)
    d = client.get("/api/dashboard", headers=h).json()
    ledger = d["seal_ledger"]
    assert "LOT-TC-07" in {item["lot_code"] for item in ledger["late_seal_items"]}
    assert ledger["late_seals"] == len(ledger["late_seal_items"])
    assert ledger["consistent"] is (ledger["late_seals"] == 0)
    assert ledger["mutex_key"] == "闭批封样互斥"
    # 关批后新封不得混入可封齐套假绿
    assert "LOT-TC-07" not in d["seal_ready_lots"]


def test_dashboard_no_late_seal_after_gate(client, closed_slot):
    """闸生效后：新关批矿批不得产生任何关闭后正式封样。"""
    h = closed_slot["headers"]
    lot = closed_slot["lot"]
    d = client.get("/api/dashboard", headers=h).json()
    late_lots = {item["lot_code"] for item in d["seal_ledger"]["late_seal_items"]}
    assert lot["code"] not in late_lots
    assert d["seal_ledger"]["closed_lot_drafts"] >= 1


def test_seed_incident_lot_tc_07_visible(client):
    """事故夹具「LOT-TC-07 closed 仍 seal SMP」须在总览可见并被挡。"""
    h = _login(client)
    d = client.get("/api/dashboard", headers=h).json()
    bans = {b["lot_code"]: b for b in d["seal_ban"]}
    assert "LOT-TC-07" in bans
    ban = bans["LOT-TC-07"]
    assert ban["sealable"] is False
    assert ban["closed_at"]
    assert "LOT-TC-07" not in d["seal_ready_lots"]


def test_failed_seal_does_not_turn_board_green(client, closed_slot):
    """拒写后总览计数不得朝「可封」漂移。"""
    h = closed_slot["headers"]
    lot = closed_slot["lot"]
    before = client.get("/api/dashboard", headers=h).json()
    r = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-BLK-{uuid.uuid4().hex[:6]}", "lot_id": lot["id"], "weight_kg": 2.0},
    )
    assert r.status_code == 409, r.text
    after = client.get("/api/dashboard", headers=h).json()
    assert after["seal_ready_draft"] == before["seal_ready_draft"]
    assert after["seal_blocked_draft"] == before["seal_blocked_draft"]
    assert after["samples_draft"] == before["samples_draft"]
    assert after["seal_ready_draft"] + after["seal_blocked_draft"] == after["samples_draft"]

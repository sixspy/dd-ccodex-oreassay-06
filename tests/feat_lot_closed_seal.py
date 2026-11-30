"""闭批封样闸 — 样票旁路红测（oreassay-06）.

甲路径：矿批关闭后正式样区整笔拒写回滚，样票正式区禁止增行。
乙路径：闭批意图只许影子封样草案，正式样区零改，重开批后原子升正。

两条取舍口径分开断言，不混用。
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

DB_FILE = ROOT / "data" / "test_feat_lot_closed_seal.db"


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


def _new_lot(client, h, tag="TC07"):
    r = client.post(
        "/api/lots",
        headers=h,
        json={
            "code": f"LOT-{tag}-{uuid.uuid4().hex[:6]}",
            "mine_id": 1,
            "ore_kind": "铜精矿",
            "gross_tonnes": 800.0,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def _samples(client, h, lot_id):
    r = client.get(f"/api/samples?lot_id={lot_id}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def closed_slot(client):
    """〈闭批己槽〉：开放批挂草稿样后关批，返回批、草稿样与登录头。"""
    h = _login(client)
    lot = _new_lot(client, h)
    r = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-{uuid.uuid4().hex[:6]}", "lot_id": lot["id"], "weight_kg": 2.3},
    )
    assert r.status_code == 200, r.text
    sample = r.json()
    closed = client.post(f"/api/lots/{lot['id']}/close", headers=h)
    assert closed.status_code == 200, closed.text
    body = closed.json()
    assert body["status"] == "closed"
    assert body["closed_at"]
    return {"headers": h, "lot": body, "sample": sample}


def test_close_requires_open_or_assaying_lot(client):
    """已发运批不得直接关批。"""
    h = _login(client)
    r = client.post("/api/lots/4/close", headers=h)
    assert r.status_code == 409, r.text


def test_closed_lot_rejects_new_sample(client, closed_slot):
    """甲路径：closed 批新建样票整笔拒写，样票正式区零增行。"""
    h = closed_slot["headers"]
    lot = closed_slot["lot"]
    before = len(_samples(client, h, lot["id"]))
    r = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-BLK-{uuid.uuid4().hex[:6]}", "lot_id": lot["id"], "weight_kg": 2.0},
    )
    assert r.status_code == 409, r.text
    detail = str(r.json()["detail"])
    assert lot["code"] in detail, "拒封须写批号"
    assert "已于" in detail and "关闭" in detail, "拒封须写关闭时刻"
    assert "禁止新封样" in detail
    after = _samples(client, h, lot["id"])
    assert len(after) == before, "样票正式区禁止增行"


def test_closed_lot_rejects_formal_seal(client, closed_slot):
    """甲路径：closed 批既有草稿样正式封样整笔拒写回滚。"""
    h = closed_slot["headers"]
    lot = closed_slot["lot"]
    sample = closed_slot["sample"]
    r = client.post(f"/api/samples/{sample['id']}/seal", headers=h)
    assert r.status_code == 409, r.text
    detail = str(r.json()["detail"])
    assert lot["code"] in detail
    assert "已于" in detail and "关闭" in detail, "拒封须写关闭时刻"
    assert "禁止新封样" in detail
    row = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert row["status"] == "draft", "正式样区禁止改态"
    assert row["sealed_at"] is None
    assert row["sealed_by"] is None


def test_closed_lot_shadow_seal_draft_only(client, closed_slot):
    """乙路径：闭批意图只落影子封样草案，正式样区零改。"""
    h = closed_slot["headers"]
    lot = closed_slot["lot"]
    sample = closed_slot["sample"]
    before = _samples(client, h, lot["id"])
    r = client.post(
        f"/api/samples/{sample['id']}/seal",
        headers=h,
        params={"intent": "shadow"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["intent"] == "shadow"
    assert body["seal_kind"] == "shadow"
    assert body["lot_code"] == lot["code"]
    draft_id = body["shadow_draft"]["id"]
    after = _samples(client, h, lot["id"])
    assert len(after) == len(before), "影子不得落正式样票"
    formal = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert formal["status"] == "draft"
    assert formal["sealed_at"] is None
    shadow = client.get(f"/api/shadow-seals/{draft_id}", headers=h)
    assert shadow.status_code == 200, shadow.text
    assert shadow.json()["lot_id"] == lot["id"]
    assert shadow.json()["status"] == "shadow"


def test_reopen_promotes_shadow_atomically(client, closed_slot):
    """重开批后原子升正：影子转正，正式样区恰好 +1。"""
    h = closed_slot["headers"]
    lot = closed_slot["lot"]
    sample = closed_slot["sample"]
    body = client.post(
        f"/api/samples/{sample['id']}/seal",
        headers=h,
        params={"intent": "shadow"},
    ).json()
    draft_id = body["shadow_draft"]["id"]
    reopened = client.post(f"/api/lots/{lot['id']}/reopen", headers=h, json={"reason": "复检补封"})
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["status"] == "assaying"
    promoted = client.post(f"/api/shadow-seals/{draft_id}/promote", headers=h)
    assert promoted.status_code == 200, promoted.text
    row = promoted.json()
    assert row["status"] == "sealed"
    assert row["sealed_by"]
    assert row["sealed_at"]
    again = client.post(f"/api/shadow-seals/{draft_id}/promote", headers=h)
    assert again.status_code == 409, "影子只可升正一次"


def test_promote_rejected_while_lot_closed(client, closed_slot):
    """未重开批前影子不得升正，正式样区零改。"""
    h = closed_slot["headers"]
    sample = closed_slot["sample"]
    draft_id = client.post(
        f"/api/samples/{sample['id']}/seal",
        headers=h,
        params={"intent": "shadow"},
    ).json()["shadow_draft"]["id"]
    r = client.post(f"/api/shadow-seals/{draft_id}/promote", headers=h)
    assert r.status_code == 409, r.text
    assert client.get(f"/api/samples/{sample['id']}", headers=h).json()["status"] == "draft"

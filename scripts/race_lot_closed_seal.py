"""互斥压测：race_lot_closed_seal — 闭批封样互斥双抢.

两段压测：
  甲段 自由双抢：两线程同时对 closed 矿批同一草稿样发起影子封样，
        断言无锁双成（每轮至多一方 200），正式样区零改。
  乙段 占位双抢：一方先持「闭批封样互斥」，两方再同争，
        断言持锁期间双方皆不得成，争用痕记 contended，正式样区零改。
"""
from __future__ import annotations

import sys
import threading
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

import db as dbmod  # noqa: E402
from app import app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

BAN_LOCK_KEY = "闭批封样互斥"


def _login(client, username="assayer", password="assay123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def _fresh_closed_slot(client, h):
    """每轮重建：开放批挂草稿样后关批，保证同一批同一样双方同争。"""
    lot = client.post(
        "/api/lots",
        headers=h,
        json={
            "code": f"LOT-RACE-{uuid.uuid4().hex[:6]}",
            "mine_id": 1,
            "ore_kind": "铜精矿",
            "gross_tonnes": 640.0,
        },
    ).json()
    sample = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-RACE-{uuid.uuid4().hex[:6]}", "lot_id": lot["id"], "weight_kg": 2.0},
    ).json()
    closed = client.post(f"/api/lots/{lot['id']}/close", headers=h)
    assert closed.status_code == 200, closed.text
    return lot, sample


def _seal(client, headers, sample_id):
    return client.post(
        f"/api/samples/{sample_id}/seal", headers=headers, params={"intent": "shadow"}
    )


def _assert_formal_untouched(client, h, sample_id):
    formal = client.get(f"/api/samples/{sample_id}", headers=h).json()
    assert formal["status"] == "draft", f"正式样区被改：{formal['status']}"
    assert formal["sealed_at"] is None


def _run_pair(fn):
    barrier = threading.Barrier(2)
    out: dict[str, object] = {}

    def wrap(role):
        barrier.wait()
        try:
            out[role] = fn(role)
        except Exception as exc:  # noqa: BLE001
            out[role] = exc

    threads = [threading.Thread(target=wrap, args=(r,)) for r in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def _hold_as_other_seat(reason: str) -> None:
    """模拟他席（质检条席位）先占「闭批封样互斥」。"""
    import sqlite3

    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "INSERT OR REPLACE INTO lock_holds(resource_key,holder,reason,acquired_at) VALUES(?,?,?,?)",
        (BAN_LOCK_KEY, "质检席位", reason, 0.0),
    )
    conn.commit()
    conn.close()


def _release_other_seat() -> None:
    import sqlite3

    conn = sqlite3.connect(DB_PATH)
    conn.execute("DELETE FROM lock_holds WHERE resource_key=?", (BAN_LOCK_KEY,))
    conn.commit()
    conn.close()


def main(rounds: int = 12) -> int:
    global DB_PATH
    DB_PATH = ROOT / "data" / "race_lot_closed_seal.db"
    dbmod.DB_PATH = DB_PATH
    if DB_PATH.exists():
        DB_PATH.unlink()
    dbmod.init_db()
    client = TestClient(app)
    h = _login(client)
    rival = _login(client, "admin", "admin123")
    holders = {"a": h, "b": rival}

    double_success = 0
    formal_touched = 0
    contended_seen = 0

    # 甲段：自由双抢
    for _ in range(rounds):
        lot, sample = _fresh_closed_slot(client, h)
        out = _run_pair(lambda role: _seal(client, holders[role], sample["id"]).status_code)
        codes = [c for c in out.values() if isinstance(c, int)]
        if sum(1 for c in codes if c == 200) > 1:
            double_success += 1
        _assert_formal_untouched(client, h, sample["id"])

    # 乙段：他席占位双抢（质检条席位先持互斥）
    for _ in range(rounds):
        lot, sample = _fresh_closed_slot(client, h)
        _hold_as_other_seat(f"他席占位 {lot['code']}")
        before = len(
            client.get(f"/api/locks/traces?resource_key={BAN_LOCK_KEY}", headers=h).json()
        )
        out = _run_pair(lambda role: _seal(client, holders[role], sample["id"]).status_code)
        codes = [c for c in out.values() if isinstance(c, int)]
        if any(c == 200 for c in codes):
            double_success += 1
        _assert_formal_untouched(client, h, sample["id"])
        traces = client.get(
            f"/api/locks/traces?resource_key={BAN_LOCK_KEY}", headers=h
        ).json()
        fresh = traces[: len(traces) - before]
        if any(t["outcome"] == "contended" for t in fresh):
            contended_seen += 1
        _release_other_seat()

    print(
        f"race_lot_closed_seal: rounds={rounds} double_success={double_success} "
        f"formal_touched={formal_touched} contended_seen={contended_seen}/{rounds}"
    )
    ok = double_success == 0 and formal_touched == 0 and contended_seen > 0
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

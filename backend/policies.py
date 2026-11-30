"""业务写路径策略 — 封样、品位证、扣湿、交割、发运、闭批封样闸。"""
from __future__ import annotations

import sqlite3

from fastapi import HTTPException

from locks import try_acquire
from models import LOT_SEAL_MUTEX_KEY, SEALABLE_LOT_STATES


def get_lot(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
    if not row:
        raise HTTPException(404, "矿批不存在")
    return row


def require_lot_open(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = get_lot(conn, lot_id)
    if row["status"] == "closed":
        raise HTTPException(409, closed_lot_detail(row))
    if row["status"] not in SEALABLE_LOT_STATES:
        raise HTTPException(409, f"矿批状态为 {row['status']}，不可继续取样封样")
    return row


def closed_lot_detail(row: sqlite3.Row) -> str:
    """拒封话术固定带批号与关闭时刻。"""
    from db import fmt_ts

    return f"矿批 {row['code']} 已于 {fmt_ts(row['closed_at'])} 关闭，禁止新封样"


def seal_mutex_holder(conn: sqlite3.Connection) -> str | None:
    from locks import _holder

    return _holder(conn, LOT_SEAL_MUTEX_KEY)


def _contended(conn: sqlite3.Connection, lot: sqlite3.Row, holder: str, current: str) -> None:
    from locks import record_trace

    record_trace(
        conn,
        LOT_SEAL_MUTEX_KEY,
        contender=holder,
        holder=current,
        outcome="contended",
        detail=f"{lot['code']} closed_at={lot['closed_at']}",
    )
    # 争用痕须落库可复核：抛错前先提交，业务事务本身零改。
    conn.commit()
    raise HTTPException(
        409,
        {
            "reason": "lot_seal_mutex",
            "resource_key": LOT_SEAL_MUTEX_KEY,
            "lot_code": lot["code"],
            "closed_at": lot["closed_at"],
            "holder": current,
        },
    )


def assert_seal_not_blocked(conn: sqlite3.Connection, lot: sqlite3.Row, holder: str) -> None:
    """闭批封样互斥：closed 批的封样占位键被他人持有时，败方不得刷绿。

    仅检不占；对 closed 矿批生效，避免牵连开放批的常态封样。
    """
    if lot["status"] != "closed":
        return
    current = seal_mutex_holder(conn)
    if current and current != holder:
        _contended(conn, lot, holder, current)


def acquire_seal_mutex(conn: sqlite3.Connection, lot: sqlite3.Row, holder: str) -> None:
    """闭批影子封样临界区：抢「闭批封样互斥」，败方记争用痕并拒写。"""
    from locks import record_trace

    if not try_acquire(conn, LOT_SEAL_MUTEX_KEY, holder, f"闭批封样 {lot['code']}"):
        _contended(conn, lot, holder, seal_mutex_holder(conn) or "unknown")
    record_trace(
        conn,
        LOT_SEAL_MUTEX_KEY,
        contender=holder,
        holder=holder,
        outcome="granted",
        detail=f"{lot['code']} shadow",
    )


def require_sample_sealed(conn: sqlite3.Connection, sample_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM sample_seals WHERE id=?", (sample_id,)).fetchone()
    if not row:
        raise HTTPException(404, "矿样不存在")
    if row["status"] != "sealed":
        raise HTTPException(409, "须先封样冻结方可出具正式品位证")
    return row


def count_official_certs(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COUNT(*) c FROM grade_certs WHERE cert_kind='official' AND status='active'"
    ).fetchone()["c"]


def require_moisture_locked(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM moisture_cuts WHERE lot_id=? AND status='locked' ORDER BY id DESC LIMIT 1",
        (lot_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须先锁定扣湿系数方可回写交割吨位")
    return row


def require_official_grade(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT gc.* FROM grade_certs gc
        JOIN sample_seals ss ON ss.id = gc.sample_id
        WHERE ss.lot_id=? AND gc.cert_kind='official' AND gc.status='active'
        ORDER BY gc.id DESC LIMIT 1
        """,
        (lot_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须有有效正式品位证方可交割")
    return row


def require_settle_posted(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM settle_tonnes WHERE lot_id=? AND status='posted' ORDER BY id DESC LIMIT 1",
        (lot_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须先回写交割吨位方可发运放行")
    return row


def guard_write_path(
    conn: sqlite3.Connection,
    resource_key: str,
    holder: str,
    *,
    mandatory: bool = True,
) -> None:
    """争用关键写路径时尝试持有化验台锁。"""
    if not try_acquire(conn, resource_key, holder, "写路径守卫"):
        if mandatory:
            raise HTTPException(409, f"写路径资源被占用：{resource_key}")

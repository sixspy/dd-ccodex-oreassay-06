"""矿批台账。"""
from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from locks import _holder, release, try_acquire
from models import LOT_SEAL_MUTEX_KEY

router = APIRouter(prefix="/api/lots", tags=["lots"])

CLOSEABLE_STATES = ("open", "assaying", "settling")
REOPEN_TARGET = "assaying"


class LotBody(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    mine_id: int
    ore_kind: str
    gross_tonnes: float
    note: str = ""


class ReopenBody(BaseModel):
    reason: str = ""


@router.get("")
def list_lots(
    user=Depends(current_user),
    mine_id: int | None = Query(None),
    status: str | None = Query(None),
):
    with connect() as conn:
        q = "SELECT l.*, m.name mine_name FROM ore_lots l JOIN mines m ON m.id=l.mine_id WHERE 1=1"
        args: list = []
        if mine_id:
            q += " AND l.mine_id=?"
            args.append(mine_id)
        if status:
            q += " AND l.status=?"
            args.append(status)
        q += " ORDER BY l.id DESC"
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/{lot_id}")
def get_lot(lot_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute(
            "SELECT l.*, m.name mine_name FROM ore_lots l JOIN mines m ON m.id=l.mine_id WHERE l.id=?",
            (lot_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "矿批不存在")
        return row_to_dict(row)


@router.post("")
def create_lot(body: LotBody, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        mine = conn.execute("SELECT id FROM mines WHERE id=?", (body.mine_id,)).fetchone()
        if not mine:
            raise HTTPException(404, "矿山不存在")
        if conn.execute("SELECT id FROM ore_lots WHERE code=?", (body.code,)).fetchone():
            raise HTTPException(409, "矿批号重复")
        cur = conn.execute(
            "INSERT INTO ore_lots(code,mine_id,ore_kind,gross_tonnes,status,sampled_at,note) "
            "VALUES(?,?,?,?,?,?,?)",
            (body.code, body.mine_id, body.ore_kind, body.gross_tonnes, "open", time.time(), body.note),
        )
        lid = cur.lastrowid
        audit(conn, user["username"], "lot.create", body.code, f"{body.gross_tonnes}t")
        record_change(conn, "ore_lots", lid, "status", "", "open", user["username"])
        conn.commit()
        return get_lot(lid, user)


@router.post("/{lot_id}/mark-assaying")
def mark_assaying(lot_id: int, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        row = conn.execute("SELECT * FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿批不存在")
        if row["status"] != "open":
            raise HTTPException(409, "仅开放矿批可进入化验中")
        conn.execute("UPDATE ore_lots SET status='assaying' WHERE id=?", (lot_id,))
        record_change(conn, "ore_lots", lot_id, "status", row["status"], "assaying", user["username"])
        audit(conn, user["username"], "lot.assaying", row["code"], "进入化验")
        conn.commit()
        return get_lot(lot_id, user)


@router.post("/{lot_id}/close")
def close_lot(lot_id: int, user=Depends(require_roles("assayer", "admin"))):
    """闭批：样流止。关批即占位「闭批封样互斥」，拒封话术带批号与关闭时刻。"""
    with connect() as conn:
        row = conn.execute("SELECT * FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿批不存在")
        if row["status"] == "closed":
            raise HTTPException(409, f"矿批 {row['code']} 已关闭，无需重复关批")
        if row["status"] not in CLOSEABLE_STATES:
            raise HTTPException(409, f"矿批状态为 {row['status']}，不可关批")
        now = time.time()
        if not try_acquire(conn, LOT_SEAL_MUTEX_KEY, user["username"], f"闭批 {row['code']}"):
            raise HTTPException(409, "闭批封样互斥占位被占用，稍后重试")
        conn.execute(
            "UPDATE ore_lots SET status='closed', closed_at=?, closed_by=? WHERE id=?",
            (now, user["username"], lot_id),
        )
        record_change(conn, "ore_lots", lot_id, "status", row["status"], "closed", user["username"])
        audit(conn, user["username"], "lot.close", row["code"], f"关批 {now}")
        # 关批临界区结束即释放占位；闭批禁令由矿批态本身承载，不靠长持锁。
        release(conn, LOT_SEAL_MUTEX_KEY, user["username"])
        conn.commit()
        return get_lot(lot_id, user)


@router.post("/{lot_id}/reopen")
def reopen_lot(lot_id: int, body: ReopenBody, user=Depends(require_roles("assayer", "admin"))):
    """重开批：仅限已关闭批，回到化验中；解「闭批封样互斥」占位。"""
    with connect() as conn:
        row = conn.execute("SELECT * FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿批不存在")
        if row["status"] != "closed":
            raise HTTPException(409, "仅已关闭矿批可重开")
        conn.execute(
            "UPDATE ore_lots SET status=?, closed_at=NULL, closed_by='' WHERE id=?",
            (REOPEN_TARGET, lot_id),
        )
        # 解「闭批封样互斥」占位：重开可强制释放，避免他席遗留占位卡死重开。
        current = _holder(conn, LOT_SEAL_MUTEX_KEY)
        if current:
            release(conn, LOT_SEAL_MUTEX_KEY, current)
        record_change(conn, "ore_lots", lot_id, "status", "closed", REOPEN_TARGET, user["username"])
        audit(conn, user["username"], "lot.reopen", row["code"], body.reason or "重开批")
        conn.commit()
        return get_lot(lot_id, user)
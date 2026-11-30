"""取样封样。"""
from __future__ import annotations

import sqlite3
import time

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, fmt_ts, row_to_dict, rows_to_list, record_change
from locks import release
from models import LOT_SEAL_MUTEX_KEY, SEALABLE_LOT_STATES
from policies import acquire_seal_mutex, assert_seal_not_blocked, get_lot, require_lot_open

router = APIRouter(prefix="/api/samples", tags=["samples"])
shadow_router = APIRouter(prefix="/api/shadow-seals", tags=["shadow-seals"])


class SampleBody(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    lot_id: int
    weight_kg: float
    bench_label: str = ""
    note: str = ""


class ShadowBody(BaseModel):
    intention: str = ""
    note: str = ""


@router.get("")
def list_samples(
    user=Depends(current_user),
    lot_id: int | None = Query(None),
    status: str | None = Query(None),
):
    with connect() as conn:
        q = (
            "SELECT s.*, l.code lot_code, l.status lot_status FROM sample_seals s "
            "JOIN ore_lots l ON l.id=s.lot_id WHERE 1=1"
        )
        args: list = []
        if lot_id:
            q += " AND s.lot_id=?"
            args.append(lot_id)
        if status:
            q += " AND s.status=?"
            args.append(status)
        q += " ORDER BY s.id DESC"
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/{sample_id}")
def get_sample(sample_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute(
            "SELECT s.*, l.code lot_code, l.status lot_status FROM sample_seals s "
            "JOIN ore_lots l ON l.id=s.lot_id WHERE s.id=?",
            (sample_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "矿样不存在")
        return row_to_dict(row)


@shadow_router.get("/{shadow_id}")
def get_shadow(shadow_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute(
            "SELECT sh.*, s.code sample_code, l.code lot_code FROM shadow_seals sh "
            "JOIN sample_seals s ON s.id=sh.sample_id "
            "JOIN ore_lots l ON l.id=sh.lot_id WHERE sh.id=?",
            (shadow_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "影子封样草案不存在")
        return row_to_dict(row)


def _open_shadow_drafts(conn, sample_id: int) -> list:
    return rows_to_list(
        conn.execute(
            "SELECT * FROM shadow_seals WHERE sample_id=? AND status='shadow' ORDER BY id DESC",
            (sample_id,),
        ).fetchall()
    )


@shadow_router.get("")
def list_shadow_seals(
    user=Depends(current_user),
    lot_id: int | None = Query(None),
    status: str | None = Query(None),
):
    """影子封样草案台账（闭批意图侧），与正式样票分开列出。"""
    with connect() as conn:
        q = (
            "SELECT sh.*, s.code sample_code, l.code lot_code FROM shadow_seals sh "
            "JOIN sample_seals s ON s.id=sh.sample_id "
            "JOIN ore_lots l ON l.id=sh.lot_id WHERE 1=1"
        )
        args: list = []
        if lot_id:
            q += " AND sh.lot_id=?"
            args.append(lot_id)
        if status:
            q += " AND sh.status=?"
            args.append(status)
        q += " ORDER BY sh.id DESC"
        return rows_to_list(conn.execute(q, args).fetchall())


def _shadow_payload(conn, shadow_id: int) -> dict:
    row = conn.execute(
        "SELECT sh.*, s.code sample_code, l.code lot_code FROM shadow_seals sh "
        "JOIN sample_seals s ON s.id=sh.sample_id "
        "JOIN ore_lots l ON l.id=sh.lot_id WHERE sh.id=?",
        (shadow_id,),
    ).fetchone()
    return row_to_dict(row)


@router.post("")
def register_sample(body: SampleBody, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        lot = get_lot(conn, body.lot_id)
        if lot["status"] == "closed":
            # 闭批闸：正式样票区零增行；互斥败方另有争用痕。
            assert_seal_not_blocked(conn, lot, user["username"])
            raise HTTPException(409, f"矿批 {lot['code']} 已于 {fmt_ts(lot['closed_at'])} 关闭，禁止新封样")
        require_lot_open(conn, body.lot_id)
        if conn.execute("SELECT id FROM sample_seals WHERE code=?", (body.code,)).fetchone():
            raise HTTPException(409, "样品号重复")
        cur = conn.execute(
            "INSERT INTO sample_seals(code,lot_id,status,weight_kg,taken_at,bench_label,note) "
            "VALUES(?,?,?,?,?,?,?)",
            (body.code, body.lot_id, "draft", body.weight_kg, time.time(), body.bench_label, body.note),
        )
        sid = cur.lastrowid
        audit(conn, user["username"], "sample.register", body.code, f"{body.weight_kg}kg")
        record_change(conn, "sample_seals", sid, "status", "", "draft", user["username"])
        conn.commit()
        return get_sample(sid, user)


@router.post("/{sample_id}/seal")
def seal_sample(
    sample_id: int,
    user=Depends(require_roles("assayer", "admin")),
    intent: str = Query("formal"),
):
    """draft→sealed 设置 sealed_at；矿批须为开放态。

    intent=formal：正式封样；closed 批整笔拒写回滚。
    intent=shadow：闭批意图只落影子封样草案，正式样区零改。
    """
    if intent not in ("formal", "shadow"):
        raise HTTPException(422, "intent 仅支持 formal / shadow")
    with connect() as conn:
        row = conn.execute("SELECT * FROM sample_seals WHERE id=?", (sample_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿样不存在")
        if row["status"] != "draft":
            raise HTTPException(409, "仅草稿样可封样")
        lot = get_lot(conn, row["lot_id"])

        if intent == "shadow":
            if lot["status"] != "closed":
                raise HTTPException(409, "影子封样仅用于已关闭矿批")
            # 临界区：抢「闭批封样互斥」→ 判重 → 落草案，全程持锁。
            acquire_seal_mutex(conn, lot, user["username"])
            conn.commit()
            if _open_shadow_drafts(conn, sample_id):
                release(conn, LOT_SEAL_MUTEX_KEY, user["username"])
                conn.commit()
                raise HTTPException(409, "该矿样已有待升正影子草案")
            now = time.time()
            code = f"SHD-{int(now * 1000) % 10_000_000:07d}-{sample_id}"
            try:
                cur = conn.execute(
                    "INSERT INTO shadow_seals(code,sample_id,lot_id,status,intent,drafted_at,drafted_by,note) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (code, sample_id, row["lot_id"], "shadow", "shadow", now, user["username"], "闭批影子封样草案"),
                )
            except sqlite3.IntegrityError:
                # 唯一索引兜底：该样已有活跃影子草案，临界区外不得双成。
                conn.rollback()
                release(conn, LOT_SEAL_MUTEX_KEY, user["username"])
                conn.commit()
                raise HTTPException(409, "该矿样已有待升正影子草案")
            shid = cur.lastrowid
            record_change(conn, "shadow_seals", shid, "status", "", "shadow", user["username"])
            audit(conn, user["username"], "sample.shadow_seal", row["code"], lot["code"])
            release(conn, LOT_SEAL_MUTEX_KEY, user["username"])
            conn.commit()
            return {
                "ok": True,
                "intent": "shadow",
                "seal_kind": "shadow",
                "lot_code": lot["code"],
                "shadow_draft": _shadow_payload(conn, shid),
            }

        if lot["status"] == "closed":
            # 甲路径：正式封样整笔拒写回滚，样票正式区零改。
            raise HTTPException(409, f"矿批 {lot['code']} 已于 {fmt_ts(lot['closed_at'])} 关闭，禁止新封样")
        require_lot_open(conn, row["lot_id"])
        now = time.time()
        conn.execute(
            "UPDATE sample_seals SET status='sealed', sealed_at=?, sealed_by=? WHERE id=?",
            (now, user["username"], sample_id),
        )
        record_change(conn, "sample_seals", sample_id, "status", "draft", "sealed", user["username"])
        audit(conn, user["username"], "sample.seal", row["code"], "封样冻结")
        conn.commit()
        return get_sample(sample_id, user)


@shadow_router.post("/{shadow_id}/promote")
def promote_shadow(shadow_id: int, user=Depends(require_roles("assayer", "admin"))):
    """重开批后原子升正：影子→正式封样。仅当矿批已不 closed。"""
    with connect() as conn:
        sh = conn.execute("SELECT * FROM shadow_seals WHERE id=?", (shadow_id,)).fetchone()
        if not sh:
            raise HTTPException(404, "影子封样草案不存在")
        if sh["status"] != "shadow":
            raise HTTPException(409, "影子草案仅可升正一次")
        lot = get_lot(conn, sh["lot_id"])
        if lot["status"] == "closed":
            raise HTTPException(409, f"矿批 {lot['code']} 仍关闭，须重开批后再升正")
        if lot["status"] not in SEALABLE_LOT_STATES:
            raise HTTPException(409, f"矿批状态为 {lot['status']}，不可升正封样")
        sample = conn.execute("SELECT * FROM sample_seals WHERE id=?", (sh["sample_id"],)).fetchone()
        if not sample or sample["status"] != "draft":
            raise HTTPException(409, "矿样状态不可升正")
        now = time.time()
        conn.execute(
            "UPDATE sample_seals SET status='sealed', sealed_at=?, sealed_by=? WHERE id=?",
            (now, user["username"], sh["sample_id"]),
        )
        conn.execute(
            "UPDATE shadow_seals SET status='promoted', promoted_at=? WHERE id=?",
            (now, shadow_id),
        )
        record_change(conn, "sample_seals", sh["sample_id"], "status", "draft", "sealed", user["username"])
        record_change(conn, "shadow_seals", shadow_id, "status", "shadow", "promoted", user["username"])
        audit(conn, user["username"], "sample.shadow_promote", sample["code"], lot["code"])
        conn.commit()
        return get_sample(sh["sample_id"], user)

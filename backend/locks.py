"""化验台资源争用锁 — lock_events 表 + 争用痕 lock_traces。"""
from __future__ import annotations

import os
import sqlite3
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list

router = APIRouter(prefix="/api/locks", tags=["locks"])


class LockBody(BaseModel):
    resource_key: str
    reason: str = ""
    force: bool = False


def _holder(conn, resource_key: str) -> str | None:
    """当前持有者：以 lock_holds 原子占位为准。"""
    row = conn.execute(
        "SELECT holder FROM lock_holds WHERE resource_key=?", (resource_key,)
    ).fetchone()
    return row["holder"] if row else None


def try_acquire(conn, resource_key: str, holder: str, reason: str = "") -> bool:
    """原子抢锁：lock_holds 主键唯一，并发下只有一方 INSERT 成功。"""
    now = time.time()
    try:
        conn.execute(
            "INSERT INTO lock_holds(resource_key,holder,reason,acquired_at) VALUES(?,?,?,?)",
            (resource_key, holder, reason, now),
        )
    except sqlite3.IntegrityError:
        row = conn.execute(
            "SELECT holder FROM lock_holds WHERE resource_key=?", (resource_key,)
        ).fetchone()
        return bool(row and row["holder"] == holder)
    code = f"LK-{int(now * 1000) % 10_000_000:07d}-{os.urandom(2).hex()}"
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (code, resource_key, holder, "acquire", reason, now),
    )
    return True


def release(conn, resource_key: str, holder: str | None = None) -> None:
    cur = _holder(conn, resource_key)
    if not cur:
        return
    if holder and cur != holder:
        raise HTTPException(409, "仅持有者方可释放")
    conn.execute("DELETE FROM lock_holds WHERE resource_key=?", (resource_key,))
    code = f"LKR-{int(time.time() * 1000) % 10_000_000:07d}-{os.urandom(2).hex()}"
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (code, resource_key, holder or cur, "release", "", time.time()),
    )


def record_trace(
    conn,
    resource_key: str,
    *,
    contender: str,
    holder: str,
    outcome: str,
    detail: str = "",
) -> None:
    """记争用痕：抢锁成败可复核（granted / contended）。"""
    code = f"LT-{int(time.time() * 1000) % 10_000_000:07d}-{os.urandom(2).hex()}"
    conn.execute(
        "INSERT INTO lock_traces(code,resource_key,contender,holder,outcome,detail,created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (code, resource_key, contender, holder, outcome, detail, time.time()),
    )


@router.get("")
def list_lock_events(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute("SELECT * FROM lock_events ORDER BY id DESC LIMIT 200").fetchall()
        )


@router.get("/traces")
def list_traces(
    user=Depends(current_user),
    resource_key: str | None = Query(None),
    limit: int = Query(200, le=500),
):
    with connect() as conn:
        q = "SELECT * FROM lock_traces WHERE 1=1"
        args: list = []
        if resource_key:
            q += " AND resource_key=?"
            args.append(resource_key)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/active")
def list_active(user=Depends(current_user)):
    with connect() as conn:
        keys = conn.execute(
            "SELECT DISTINCT resource_key FROM lock_events"
        ).fetchall()
        out = []
        for k in keys:
            h = _holder(conn, k["resource_key"])
            if h:
                out.append({"resource_key": k["resource_key"], "holder": h})
        return out


@router.post("/acquire")
def acquire_lock(body: LockBody, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        ok = try_acquire(conn, body.resource_key, user["username"], body.reason)
        if not ok:
            row = conn.execute(
                """
                SELECT holder FROM lock_events
                WHERE resource_key=? AND action='acquire'
                ORDER BY id DESC LIMIT 1
                """,
                (body.resource_key,),
            ).fetchone()
            holder = row["holder"] if row else "未知"
            record_trace(
                conn,
                body.resource_key,
                contender=user["username"],
                holder=holder,
                outcome="contended",
                detail=body.reason,
            )
            conn.commit()
            raise HTTPException(409, f"化验台占用中：{holder}")
        audit(conn, user["username"], "lock.acquire", body.resource_key, body.reason)
        conn.commit()
        return {"ok": True, "resource_key": body.resource_key}


@router.post("/release")
def release_lock(body: LockBody, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        cur = _holder(conn, body.resource_key)
        if body.force and user["role"] == "admin" and cur and cur != user["username"]:
            release(conn, body.resource_key, None)
            audit(conn, user["username"], "lock.force_release", body.resource_key, body.reason)
            conn.commit()
            return {"ok": True, "forced": True}
        release(conn, body.resource_key, user["username"])
        audit(conn, user["username"], "lock.release", body.resource_key, body.reason)
        conn.commit()
        return {"ok": True}

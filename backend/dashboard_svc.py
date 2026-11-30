"""化验台总览。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from auth import current_user
from db import PRODUCT_META, connect, fmt_ts
from models import H3_CANDIDATES, LOT_SEAL_MUTEX_KEY, SEALABLE_LOT_STATES, SKELETON

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


def _seal_ban_rows(conn) -> list:
    """闭批封样禁令册：closed 矿批一一批号、关闭时刻、挡样数。"""
    rows = conn.execute(
        """
        SELECT l.id lot_id, l.code lot_code, l.closed_at, l.closed_by,
               (SELECT COUNT(*) FROM sample_seals s
                WHERE s.lot_id=l.id AND s.status='draft') draft_samples,
               (SELECT COUNT(*) FROM shadow_seals sh
                WHERE sh.lot_id=l.id AND sh.status='shadow') shadow_drafts
        FROM ore_lots l
        WHERE l.status='closed'
        ORDER BY l.id DESC
        """
    ).fetchall()
    return [
        {
            "lot_id": r["lot_id"],
            "lot_code": r["lot_code"],
            "closed_at": r["closed_at"],
            "closed_by": r["closed_by"],
            "draft_samples": r["draft_samples"],
            "shadow_drafts": r["shadow_drafts"],
            "sealable": False,
            "block_reason": f"矿批 {r['lot_code']} 已于 {fmt_ts(r['closed_at'])} 关闭，禁止新封样",
        }
        for r in rows
    ]


def _seal_ledger(conn) -> dict:
    """矿批态与封样册跨表联检：closed 批不得存在关闭后新封。"""
    late_rows = conn.execute(
        """
        SELECT s.code sample_code, l.code lot_code, l.closed_at, s.sealed_at
        FROM sample_seals s
        JOIN ore_lots l ON l.id=s.lot_id
        WHERE l.status='closed' AND s.sealed_at IS NOT NULL
          AND l.closed_at IS NOT NULL AND s.sealed_at > l.closed_at
        ORDER BY s.id
        """
    ).fetchall()
    late_items = [
        {
            "sample_code": r["sample_code"],
            "lot_code": r["lot_code"],
            "closed_at": r["closed_at"],
            "sealed_at": r["sealed_at"],
        }
        for r in late_rows
    ]
    closed_drafts = conn.execute(
        """
        SELECT COUNT(*) c FROM sample_seals s
        JOIN ore_lots l ON l.id=s.lot_id
        WHERE l.status='closed' AND s.status='draft'
        """
    ).fetchone()["c"]
    shadow_live = conn.execute(
        "SELECT COUNT(*) c FROM shadow_seals WHERE status='shadow'"
    ).fetchone()["c"]
    return {
        "late_seals": len(late_items),
        "late_seal_items": late_items,
        "closed_lot_drafts": closed_drafts,
        "shadow_drafts": shadow_live,
        "consistent": len(late_items) == 0,
        "mutex_key": LOT_SEAL_MUTEX_KEY,
    }


@router.get("")
def dashboard(user=Depends(current_user)):
    with connect() as conn:
        def c(sql: str, args=()) -> int:
            return conn.execute(sql, args).fetchone()[0]

        lots_by = {
            r["status"]: r["c"]
            for r in conn.execute("SELECT status, COUNT(*) c FROM ore_lots GROUP BY status").fetchall()
        }
        samples_sealed = c("SELECT COUNT(*) FROM sample_seals WHERE status='sealed'")
        samples_draft = c("SELECT COUNT(*) FROM sample_seals WHERE status='draft'")
        official_certs = c(
            "SELECT COUNT(*) FROM grade_certs WHERE cert_kind='official' AND status='active'"
        )
        moisture_locked = c("SELECT COUNT(*) FROM moisture_cuts WHERE status='locked'")
        settle_posted = c("SELECT COUNT(*) FROM settle_tonnes WHERE status='posted'")
        ship_released = c("SELECT COUNT(*) FROM ship_releases WHERE status='released'")
        pending_assay = c("SELECT COUNT(*) FROM assay_runs WHERE status='running'")

        ban = _seal_ban_rows(conn)
        blocked_lot_ids = {b["lot_id"] for b in ban}
        placeholders = ",".join("?" for _ in SEALABLE_LOT_STATES)
        ready_draft = conn.execute(
            f"""
            SELECT COUNT(*) c FROM sample_seals s
            JOIN ore_lots l ON l.id=s.lot_id
            WHERE s.status='draft' AND l.status IN ({placeholders})
            """,
            SEALABLE_LOT_STATES,
        ).fetchone()["c"]
        blocked_draft = conn.execute(
            """
            SELECT COUNT(*) c FROM sample_seals s
            JOIN ore_lots l ON l.id=s.lot_id
            WHERE s.status='draft' AND l.status='closed'
            """
        ).fetchone()["c"]
        ready_lots = [
            r["code"]
            for r in conn.execute(
                f"""
                SELECT DISTINCT l.code FROM sample_seals s
                JOIN ore_lots l ON l.id=s.lot_id
                WHERE s.status='draft' AND l.status IN ({placeholders})
                ORDER BY l.code
                """,
                SEALABLE_LOT_STATES,
            ).fetchall()
        ]

        return {
            "product": PRODUCT_META["name"],
            "domain": PRODUCT_META["domain"],
            "sub": PRODUCT_META["sub"],
            "skeleton": SKELETON,
            "h3_candidates": list(H3_CANDIDATES),
            "mines": c("SELECT COUNT(*) FROM mines"),
            "ore_lots": c("SELECT COUNT(*) FROM ore_lots"),
            "lots_by_status": lots_by,
            "closed_lots": c("SELECT COUNT(*) FROM ore_lots WHERE status='closed'"),
            "samples_sealed": samples_sealed,
            "samples_draft": samples_draft,
            "seal_ready_draft": ready_draft,
            "seal_blocked_draft": blocked_draft,
            "seal_ready_lots": ready_lots,
            "seal_ban": ban,
            "seal_ledger": _seal_ledger(conn),
            "official_grade_certs": official_certs,
            "moisture_locked": moisture_locked,
            "settle_posted": settle_posted,
            "ship_released": ship_released,
            "assay_running": pending_assay,
            "open_rejects": c("SELECT COUNT(*) FROM reject_reasays WHERE status='open'"),
            "lab_benches": c("SELECT COUNT(*) FROM lab_benches"),
        }

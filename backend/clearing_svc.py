"""出清演算：正式须已关闸；试算不写正式快照。

gridclear-13 口径（择甲，禁双轨）：
  * 正式出清前核对 CIM 拓扑桥接空桩的版本与新鲜度，客户端回传的演算输入戳
    必须等于库内最新空桩版本；过期/不一致整笔拒绝。
  * 空桩新鲜度校验与正式结果（clearing_runs + clearing_snapshots）在同一
    ``BEGIN IMMEDIATE`` 事务内完成；事务内再次复核新鲜度，过期即回滚，
    正式结果表零增，不落任何影子演算草稿。
  * 出清结果行携带 topology_version / topology_reading_id / topology_synced_at，
    与空桩读数同窗可断言。
  * 空桩演算互斥另起（复用 row_locks，锁键 clearing:period:{id}:topo:{版本}）：
    同一时段同一空桩版本只开一写口，争用败方只留审计痕，正式结果栏禁写。
    锁随成功事务提交落库；重跑须经 /api/locks/release 显式释放，或刷新拓扑
    空桩换新版本戳，避免同一空桩版本既有正式行又被第二写口覆盖。
"""
from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from auth import AuthHeader, require_dispatcher
from clearing_engine import merit_order_clear, replay_clearing_audit, validate_segment_curve
from db import (
    connect,
    gate_is_closed,
    now_iso,
    now_ts,
    topology_freshness,
    write_audit,
)

router = APIRouter(tags=["clearing"])

ACTION_CLEARING_FAILED_STALE = "出清失败：拓扑空桩过期"
ACTION_CLEARING_FAILED_VERSION = "出清失败：拓扑版本不一致"
ACTION_CLEARING_MUTEX_LOST = "出清演算互斥失败"


def _mutex_key(period_id: int, topology_version: str) -> str:
    return f"clearing:period:{period_id}:topo:{topology_version}"


class RunClearingIn(BaseModel):
    period_id: int
    run_mode: str = Field(pattern="^(formal|trial)$")
    price_cap: float = 1500.0
    # 演算输入戳：客户端读到的 CIM 拓扑空桩版本；服务端以库内读数为准复核
    topology_version: str | None = None


def _record_failure(actor: str, action: str, period_id: int, payload: dict) -> None:
    """失败留痕须独立提交，避免与已回滚的演算事务同生共死。"""
    with connect() as conn:
        write_audit(conn, actor, action, f"period:{period_id}", payload)
        conn.commit()


def _current_freshness(conn: sqlite3.Connection) -> dict:
    return topology_freshness(conn, "cim_topology_bridge")


@router.get("/api/clearings/runs")
def list_runs(authorization: AuthHeader):
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT cr.*, dp.period_code, md.trade_date
               FROM clearing_runs cr
               JOIN delivery_periods dp ON dp.id=cr.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               ORDER BY cr.id DESC LIMIT 100"""
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/clearings/run")
def run_clearing(body: RunClearingIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)

    if body.run_mode == "trial":
        return _run_trial(body, user)
    return _run_formal(body, user)


def _calc_payload(conn, body, outcome) -> dict:
    return {
        "outcome": replay_clearing_audit(outcome),
        "slices": [
            {
                "unit_code": s.unit_code,
                "segment_no": s.segment_no,
                "cleared_mwh": s.cleared_mwh,
                "offer_price": s.offer_price,
            }
            for s in outcome.slices
        ],
        "supply_stack": list(outcome.supply_stack),
    }


def _load_outcome(conn, body):
    per = conn.execute(
        "SELECT id, demand_mwh FROM delivery_periods WHERE id=?",
        (body.period_id,),
    ).fetchone()
    if not per:
        raise HTTPException(404, "交割时段不存在")

    segments = conn.execute(
        """SELECT unit_code, segment_no, price_yuan_mwh, quantity_mwh
           FROM bid_segments WHERE period_id=? AND bid_status='submitted'""",
        (body.period_id,),
    ).fetchall()
    seg_list = [dict(s) for s in segments]
    issues = validate_segment_curve(seg_list)
    if issues:
        raise HTTPException(400, "报价段校验失败: " + "; ".join(issues[:3]))

    demand_slices = [
        {
            "participant_key": "grid_demand",
            "demand_mwh": float(per["demand_mwh"]),
            "max_price_yuan_mwh": body.price_cap,
        }
    ]
    return merit_order_clear(seg_list, demand_slices, price_cap=body.price_cap)


def _run_trial(body: RunClearingIn, user: str) -> dict:
    with connect() as conn:
        outcome = _load_outcome(conn, body)
        fresh = _current_freshness(conn)
        if body.topology_version and body.topology_version != fresh["topology_version"]:
            # 试算允许版本漂移，但须在结果里标注，不得冒充已对齐
            version_mismatch = True
        else:
            version_mismatch = False
        payload = _calc_payload(conn, body, outcome)
        payload["topology"] = {
            "topology_version": fresh["topology_version"],
            "is_stale": fresh["is_stale"],
            "client_stamp": body.topology_version,
            "version_mismatch": version_mismatch,
        }
        run_id = _insert_run(
            conn,
            body,
            user,
            outcome,
            payload,
            fresh,
            input_stale=fresh["is_stale"] or version_mismatch,
        )
        snapshot_id = _insert_snapshot(conn, run_id, body, outcome, payload, "trial")
        write_audit(
            conn,
            user,
            "跑出清",
            f"period:{body.period_id}",
            {
                "mode": "trial",
                "run_id": run_id,
                "snapshot_id": snapshot_id,
                "topology_version": fresh["topology_version"],
                "topology_input_stale": fresh["is_stale"] or version_mismatch,
            },
        )
        conn.commit()

    return {
        "run_id": run_id,
        "snapshot_id": snapshot_id,
        "run_mode": "trial",
        "marginal_price_yuan_mwh": outcome.marginal_price,
        "total_cleared_mwh": outcome.total_cleared_mwh,
        "persisted_formal_snapshot": False,
        "topology_version": fresh["topology_version"],
        "topology_input_stale": fresh["is_stale"] or version_mismatch,
        "audit": payload["outcome"],
    }


def _run_formal(body: RunClearingIn, user: str) -> dict:
    conn = connect()
    conn.isolation_level = None  # 显式控制 BEGIN IMMEDIATE / COMMIT / ROLLBACK
    try:
        per = conn.execute(
            "SELECT id FROM delivery_periods WHERE id=?", (body.period_id,)
        ).fetchone()
        if not per:
            raise HTTPException(404, "交割时段不存在")
        if not gate_is_closed(conn, body.period_id):
            raise HTTPException(409, "申报闸未关，禁止正式出清")

        fresh = _current_freshness(conn)
        if fresh["is_stale"]:
            _record_failure(
                user,
                ACTION_CLEARING_FAILED_STALE,
                body.period_id,
                {
                    "topology_version": fresh["topology_version"],
                    "synced_at": fresh["synced_at"],
                    "stale_reason": fresh["stale_reason"],
                    "client_stamp": body.topology_version,
                },
            )
            raise HTTPException(
                409,
                "拓扑空桩读数过期（%s），禁止正式出清"
                % (fresh["stale_reason"] or "超出 ttl"),
            )
        if body.topology_version and body.topology_version != fresh["topology_version"]:
            _record_failure(
                user,
                ACTION_CLEARING_FAILED_VERSION,
                body.period_id,
                {
                    "client_stamp": body.topology_version,
                    "server_version": fresh["topology_version"],
                },
            )
            raise HTTPException(
                409,
                "演算输入戳与库内拓扑空桩版本不一致，禁止正式出清",
            )

        # 空桩演算互斥：单写口。复用 row_locks，整段事务内抢锁，失败方只留痕。
        lock_key = _mutex_key(body.period_id, fresh["topology_version"])
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
                   VALUES (?,?,?,?)""",
                (lock_key, user, now_ts(), 300),
            )
        except sqlite3.IntegrityError:
            conn.execute("ROLLBACK")
            holder = conn.execute(
                "SELECT holder FROM row_locks WHERE lock_key=?", (lock_key,)
            ).fetchone()
            _record_failure(
                user,
                ACTION_CLEARING_MUTEX_LOST,
                body.period_id,
                {
                    "holder": holder["holder"] if holder else None,
                    "lock_key": lock_key,
                    "topology_version": fresh["topology_version"],
                },
            )
            raise HTTPException(
                409,
                "出清演算互斥：该时段该拓扑版本已有演算写口占用",
            )

        try:
            # 同一事务窗口内复核：空桩若在演算期间变旧，整笔回滚
            fresh_in_txn = _current_freshness(conn)
            if fresh_in_txn["is_stale"] or (
                fresh_in_txn["topology_version"] != fresh["topology_version"]
            ):
                conn.execute("ROLLBACK")
                _record_failure(
                    user,
                    ACTION_CLEARING_FAILED_STALE,
                    body.period_id,
                    {
                        "topology_version": fresh_in_txn["topology_version"],
                        "stale_reason": fresh_in_txn["stale_reason"],
                        "phase": "in_transaction",
                    },
                )
                raise HTTPException(
                    409,
                    "拓扑空桩在演算事务窗口内过期或换代，正式出清整笔回滚",
                )

            outcome = _load_outcome(conn, body)
            payload = _calc_payload(conn, body, outcome)
            payload["topology"] = {
                "topology_version": fresh_in_txn["topology_version"],
                "topology_reading_id": fresh_in_txn["reading_id"],
                "topology_synced_at": fresh_in_txn["synced_at"],
                "is_stale": False,
                "client_stamp": body.topology_version,
            }
            run_id = _insert_run(
                conn,
                body,
                user,
                outcome,
                payload,
                fresh_in_txn,
                input_stale=False,
            )
            snapshot_id = _insert_snapshot(
                conn, run_id, body, outcome, payload, "pending_seal"
            )
            write_audit(
                conn,
                user,
                "跑出清",
                f"period:{body.period_id}",
                {
                    "mode": "formal",
                    "run_id": run_id,
                    "snapshot_id": snapshot_id,
                    "topology_version": fresh_in_txn["topology_version"],
                    "topology_reading_id": fresh_in_txn["reading_id"],
                    "topology_synced_at": fresh_in_txn["synced_at"],
                },
            )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()

    return {
        "run_id": run_id,
        "snapshot_id": snapshot_id,
        "run_mode": "formal",
        "marginal_price_yuan_mwh": outcome.marginal_price,
        "total_cleared_mwh": outcome.total_cleared_mwh,
        "persisted_formal_snapshot": True,
        "topology_version": fresh_in_txn["topology_version"],
        "topology_reading_id": fresh_in_txn["reading_id"],
        "topology_synced_at": fresh_in_txn["synced_at"],
        "topology_input_stale": False,
        "audit": payload["outcome"],
    }


def _insert_run(conn, body, user, outcome, payload, fresh, *, input_stale: bool) -> int:
    cur = conn.execute(
        """INSERT INTO clearing_runs(period_id,run_mode,marginal_price,total_cleared_mwh,
           runner,created_at,payload_json,topology_version,topology_reading_id,
           topology_synced_at,topology_input_stale)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            body.period_id,
            body.run_mode,
            outcome.marginal_price,
            outcome.total_cleared_mwh,
            user,
            now_iso(),
            json.dumps(payload, ensure_ascii=False),
            fresh["topology_version"],
            fresh["reading_id"],
            fresh["synced_at"],
            1 if input_stale else 0,
        ),
    )
    return cur.lastrowid


def _insert_snapshot(conn, run_id, body, outcome, payload, status) -> int:
    cur = conn.execute(
        """INSERT INTO clearing_snapshots(run_id,period_id,snapshot_status,marginal_price,
           total_cleared_mwh,detail_json,created_at)
           VALUES (?,?,?,?,?,?,?)""",
        (
            run_id,
            body.period_id,
            status,
            outcome.marginal_price,
            outcome.total_cleared_mwh,
            json.dumps(payload, ensure_ascii=False),
            now_iso(),
        ),
    )
    return cur.lastrowid

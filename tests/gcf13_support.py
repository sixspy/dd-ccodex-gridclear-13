"""gridclear-13 测试支撑：临时库、空桩读数、登录与计数。

本模块名字不匹配 pytest 的 gc_f13_* 收集规则，避免被当作测试用例。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import db as dbm

ROOT = Path(__file__).resolve().parents[1]
TOPOLOGY_MODULE = "cim_topology_bridge"
READING_KEY = "grid_topology"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def reset_db(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(dbm, "DB_PATH", tmp_path / "t.db")
    dbm.init_db()


def put_reading(
    version: str,
    *,
    age_seconds: float = 0,
    ttl_seconds: int = 900,
    status: str = "synced",
    payload: dict | None = None,
) -> dict:
    """写入（或用版本覆盖）CIM 拓扑空桩最新读数。"""
    synced = iso_utc(utcnow() - timedelta(seconds=age_seconds))
    with dbm.connect() as conn:
        conn.execute(
            """INSERT INTO stub_readings(module,reading_key,topology_version,stub_status,
               synced_at,ttl_seconds,payload_json,created_at)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(module,reading_key) DO UPDATE SET
                 topology_version=excluded.topology_version,
                 stub_status=excluded.stub_status,
                 synced_at=excluded.synced_at,
                 ttl_seconds=excluded.ttl_seconds,
                 payload_json=excluded.payload_json""",
            (
                TOPOLOGY_MODULE,
                READING_KEY,
                version,
                status,
                synced,
                ttl_seconds,
                json.dumps(payload or {"source": "gcf13-test"}, ensure_ascii=False),
                dbm.now_iso(),
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM stub_readings WHERE module=? AND reading_key=?",
            (TOPOLOGY_MODULE, READING_KEY),
        ).fetchone()
    return dict(row)


def login(c, user: str = "dispatcher", password: str = "grid123") -> dict:
    tok = c.post(
        "/api/login", json={"username": user, "password": password}
    ).json()["token"]
    return {"Authorization": "Bearer " + tok}


def first_period(c, headers: dict) -> int:
    return c.get("/api/market/periods", headers=headers).json()["items"][0]["id"]


def close_gate(c, headers: dict, pid: int) -> None:
    resp = c.post(f"/api/gates/{pid}/close", headers=headers)
    assert resp.status_code == 200, resp.text


def formal_run(c, headers: dict, pid: int, stamp: str | None = None):
    body = {"period_id": pid, "run_mode": "formal", "price_cap": 1500.0}
    if stamp is not None:
        body["topology_version"] = stamp
    return c.post("/api/clearings/run", headers=headers, json=body)


def trial_run(c, headers: dict, pid: int, stamp: str | None = None):
    body = {"period_id": pid, "run_mode": "trial", "price_cap": 1500.0}
    if stamp is not None:
        body["topology_version"] = stamp
    return c.post("/api/clearings/run", headers=headers, json=body)


def stub_status(c, headers: dict):
    return c.get("/api/stubs/cim_topology_bridge/status", headers=headers)


def counts(pid: int) -> dict:
    with dbm.connect() as conn:

        def one(sql, params):
            return conn.execute(sql, params).fetchone()["c"]

        return {
            "formal_runs": one(
                "SELECT COUNT(*) c FROM clearing_runs WHERE period_id=? AND run_mode='formal'",
                (pid,),
            ),
            "trial_runs": one(
                "SELECT COUNT(*) c FROM clearing_runs WHERE period_id=? AND run_mode='trial'",
                (pid,),
            ),
            "runs_total": one(
                "SELECT COUNT(*) c FROM clearing_runs WHERE period_id=?", (pid,)
            ),
            "formal_snapshots": one(
                """SELECT COUNT(*) c FROM clearing_snapshots cs
                   JOIN clearing_runs cr ON cr.id=cs.run_id
                   WHERE cs.period_id=? AND cr.run_mode='formal'""",
                (pid,),
            ),
            "formal_settlements": one(
                """SELECT COUNT(*) c FROM settlement_entries
                   WHERE period_id=? AND entry_kind='formal'""",
                (pid,),
            ),
            "audit_mutex_lost": one(
                "SELECT COUNT(*) c FROM audit_logs WHERE action='出清演算互斥失败'", ()
            ),
        }


def audit_for(action: str) -> list[dict]:
    with dbm.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_logs WHERE action=? ORDER BY id", (action,)
        ).fetchall()
    return [dict(r) for r in rows]

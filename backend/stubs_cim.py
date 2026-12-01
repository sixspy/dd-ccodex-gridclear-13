"""CIM 电网拓扑桥接空桩（501 数据面；版本/新鲜度元数据可读可刷新）。"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from auth import AuthHeader, require_dispatcher, require_user
from db import (
    connect,
    now_iso,
    now_ts,
    topology_freshness,
    write_audit,
    write_history,
)

router = APIRouter(prefix="/api/stubs/cim_topology_bridge", tags=["stubs"])

MODULE = "cim_topology_bridge"
READING_KEY = "grid_topology"


class TopologyRefreshIn(BaseModel):
    topology_version: str = Field(min_length=1, max_length=120)
    ttl_seconds: int = Field(default=900, ge=1, le=86400)
    note: str = ""


@router.get("/")
def stub_info():
    return {
        "module": MODULE,
        "status": "not_implemented",
        "hint": "CIM 拓扑同步留作后续扩展",
    }


@router.get("/nodes")
def topology_nodes(authorization: AuthHeader):
    require_user(authorization)
    raise HTTPException(501, "CIM 拓扑桥接未实现")


@router.post("/sync")
def sync_topology(authorization: AuthHeader):
    require_dispatcher(authorization)
    raise HTTPException(501, "CIM 同步任务未实现")


@router.get("/status")
def topology_status(authorization: AuthHeader):
    """空桩版本与新鲜度：出清看板与演算前置校验共用同一口径。"""
    require_user(authorization)
    with connect() as conn:
        fresh = topology_freshness(conn, MODULE)
    return {
        **fresh,
        "write_path": "甲",
        "policy": "过期拓扑空桩禁算出清；新鲜度校验与正式结果同事务",
    }


@router.post("/refresh")
def refresh_topology(body: TopologyRefreshIn, authorization: AuthHeader):
    """空桩读数刷新：写入新的拓扑版本戳，不触碰 501 数据面。"""
    user = require_dispatcher(authorization)
    with connect() as conn:
        prev = conn.execute(
            "SELECT topology_version FROM stub_readings WHERE module=? AND reading_key=?",
            (MODULE, READING_KEY),
        ).fetchone()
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
                MODULE,
                READING_KEY,
                body.topology_version,
                "synced",
                now_ts(),
                body.ttl_seconds,
                json.dumps(
                    {"source": "CIM 拓扑桥接空桩", "note": body.note},
                    ensure_ascii=False,
                ),
                now_iso(),
            ),
        )
        write_history(
            conn,
            "stub_readings",
            0,
            "topology_version",
            prev["topology_version"] if prev else None,
            body.topology_version,
            user,
        )
        write_audit(
            conn,
            user,
            "刷新拓扑空桩",
            f"module:{MODULE}",
            {"topology_version": body.topology_version, "ttl_seconds": body.ttl_seconds},
        )
        conn.commit()
        fresh = topology_freshness(conn, MODULE)
    return {**fresh, "refreshed_by": user}

#!/usr/bin/env python3
"""gridclear-13 并发双请求对打：空桩演算互斥（拓扑桥接空桩）。

用途
----
起一个真实 uvicorn，将同一交割时段、同一拓扑空桩版本的两个 formal 出清请求
同时打到 /api/clearings/run，核验：

  * 恰好一方 200（胜方），一方 409（败方）；
  * clearing_runs 只增一行 formal，clearing_snapshots 只增一行；
  * 败方只留 audit_logs「出清演算互斥失败」，正式结果栏零写。

空桩演算互斥与「过期拓扑空桩禁算出清」是两条规则：互斥保证单写口，
新鲜度保证演算输入戳未过期；本脚本只对打互斥这条。

用法
----
  python scripts/race_gc_f13_topo_run.py            # 临时库 + 真实 uvicorn 对打
  python scripts/race_gc_f13_topo_run.py --help     # 查看本说明

退出码：0 单胜方且库表符合预期；1 双成 / 双败 / 库表不符；2 环境错误。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DEFAULT_TOPOLOGY_VERSION = "topo-race-gcf13"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _http_json(
    url: str,
    method: str = "GET",
    payload: dict | None = None,
    token: str | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict]:
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            data = json.loads(raw or "{}")
        except json.JSONDecodeError:
            data = {"raw": raw}
        return exc.code, data


def _wait_health(base: str, timeout_s: float = 30.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            status, _ = _http_json(base + "/api/health", timeout=2.0)
            if status == 200:
                return
        except (urllib.error.URLError, ConnectionError, OSError):
            pass
        time.sleep(0.25)
    raise RuntimeError("uvicorn 健康检查超时")


def _seed(db_path: Path, topology_version: str) -> None:
    code = (
        "import os, db\n"
        "db.init_db()\n"
        "conn = db.connect()\n"
        "conn.execute(\n"
        "    \"UPDATE stub_readings SET topology_version=?, stub_status='synced', \"\n"
        "    \"synced_at=?, ttl_seconds=900 \"\n"
        "    \"WHERE module='cim_topology_bridge' AND reading_key='grid_topology'\",\n"
        "    (os.environ['GRIDCLEAR_TOPOLOGY_VERSION'], db.now_ts()),\n"
        ")\n"
        "conn.commit()\n"
        "conn.close()\n"
    )
    subprocess.run(
        [sys.executable, "-c", code],
        check=True,
        env={
            **os.environ,
            "PYTHONPATH": str(BACKEND),
            "GRIDCLEAR_DB": str(db_path),
            "GRIDCLEAR_TOPOLOGY_VERSION": topology_version,
        },
        cwd=str(ROOT),
    )


def _db_summary(db_path: Path, period_id: int) -> dict:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        q = lambda sql, p=(): conn.execute(sql, p).fetchone()["c"]
        return {
            "formal_runs": q(
                "SELECT COUNT(*) c FROM clearing_runs WHERE period_id=? AND run_mode='formal'",
                (period_id,),
            ),
            "formal_snapshots": q(
                """SELECT COUNT(*) c FROM clearing_snapshots cs
                   JOIN clearing_runs cr ON cr.id=cs.run_id
                   WHERE cs.period_id=? AND cr.run_mode='formal'""",
                (period_id,),
            ),
            "mutex_lost_audits": q(
                "SELECT COUNT(*) c FROM audit_logs WHERE action='出清演算互斥失败'"
            ),
        }
    finally:
        conn.close()


def duel(db_path: Path, topology_version: str) -> dict:
    _seed(db_path, topology_version)
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "GRIDCLEAR_DB": str(db_path),
        "PYTHONUNBUFFERED": "1",
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app:app",
            "--app-dir",
            str(BACKEND),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(ROOT),
        env=env,
    )
    try:
        _wait_health(base)
        status, login = _http_json(
            base + "/api/login",
            "POST",
            {"username": "dispatcher", "password": "grid123"},
        )
        if status != 200:
            raise RuntimeError(f"登录失败: {status} {login}")
        token = login["token"]
        _, periods = _http_json(base + "/api/market/periods", token=token)
        period_id = periods["items"][0]["id"]
        status, gate = _http_json(
            base + f"/api/gates/{period_id}/close", "POST", {}, token=token
        )
        if status not in (200, 409):
            raise RuntimeError(f"关闸失败: {status} {gate}")

        payload = {
            "period_id": period_id,
            "run_mode": "formal",
            "price_cap": 1500.0,
            "topology_version": topology_version,
        }

        def fire(_i: int):
            return _http_json(base + "/api/clearings/run", "POST", payload, token=token)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(fire, range(2)))

        codes = sorted(s for s, _ in outcomes)
        summary = _db_summary(db_path, period_id)
        ok = (
            codes == [200, 409]
            and summary["formal_runs"] == 1
            and summary["formal_snapshots"] == 1
            and summary["mutex_lost_audits"] >= 1
        )
        return {
            "ok": ok,
            "period_id": period_id,
            "http_codes": codes,
            "responses": [
                {"status": s, "detail": d.get("detail"), "run_id": d.get("run_id")}
                for s, d in outcomes
            ],
            "db": summary,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "gridclear-13 空桩演算互斥并发对打：两个 formal 出清请求同时打向 "
            "CIM 拓扑桥接空桩同一 topology 版本，须一胜一败、败方只留痕。"
        )
    )
    parser.add_argument(
        "--topology-version",
        default=DEFAULT_TOPOLOGY_VERSION,
        help="并发对打使用的 CIM 拓扑空桩版本戳",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="隔离库文件路径；缺省用临时目录（不触碰 data/gridclear.db）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="仅输出 JSON 结果，便于 CI 断言",
    )
    args = parser.parse_args(argv)

    if args.db:
        db_path = Path(args.db).resolve()
        tmpdir = None
    else:
        tmpdir = tempfile.TemporaryDirectory(prefix="gcf13-race-")
        db_path = Path(tmpdir.name) / "race.db"

    try:
        result = duel(db_path, args.topology_version)
    except Exception as exc:  # noqa: BLE001 - 脚本需以退出码报告
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    finally:
        if tmpdir is not None:
            tmpdir.cleanup()

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print("== gridclear-13 空桩演算互斥对打 ==")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

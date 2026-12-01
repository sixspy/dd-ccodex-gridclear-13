"""gridclear-13 夹具：空桩演算互斥（争用）。

口径：
  * 演算班只开一写口：同一时段同一时刻只许一个出清演算进程写正式结果。
  * 争用败方只留痕（audit_logs 记“出清演算互斥失败”），正式结果栏禁写。
  * 空桩演算互斥另起，不与过期空桩校验混成一条规则：互斥只保证单写口，
    新鲜度仍以库内最新空桩读数为准。

失败断言：
  * 并发双请求至少一方 409，且 clearing_runs 只增一行 formal 运行，
    不得双成（双 formal 运行 / 双 formal 快照）。
  * 败方 audit 留痕存在，且败方未写 formal 结果列。
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import db as dbm
from app import app

import gcf13_support as sup

ROOT = Path(__file__).resolve().parents[1]
RACE_SCRIPT = ROOT / "scripts" / "race_gc_f13_topo_run.py"


def test_race_script_present():
    assert RACE_SCRIPT.exists(), "并发双请求脚本须存在"


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    sup.reset_db(tmp_path, monkeypatch)
    yield


@pytest.fixture()
def env():
    c = TestClient(app)
    h = sup.login(c)
    pid = sup.first_period(c, h)
    sup.close_gate(c, h, pid)
    return c, h, pid


def test_concurrent_formal_runs_one_winner(env):
    c, h, pid = env
    sup.put_reading("topo-race-fresh", age_seconds=2)
    import concurrent.futures as cf

    def one():
        # TestClient 同步；用线程池模拟并发
        return sup.formal_run(c, h, pid, "topo-race-fresh")

    with cf.ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(one) for _ in range(2)]
        results = [f.result() for f in futs]

    codes = sorted(r.status_code for r in results)
    assert codes == [200, 409], [r.text for r in results]
    winner = next(r for r in results if r.status_code == 200)
    loser = next(r for r in results if r.status_code == 409)
    assert winner.json()["run_mode"] == "formal"
    assert "互斥" in loser.json()["detail"] or "占用" in loser.json()["detail"]

    cnt = sup.counts(pid)
    assert cnt["formal_runs"] == 1, "双演算不得双成"
    assert cnt["formal_snapshots"] == 1
    assert cnt["audit_mutex_lost"] >= 1, "败方须留痕"
    lost = sup.audit_for("出清演算互斥失败")
    assert f"period:{pid}" in lost[-1]["target"]


def test_mutex_lock_visible_and_releasable_via_locks_api(env):
    """空桩演算互斥复用 row_locks：胜方写口可在锁页看到，释放后同版本可重跑。"""
    c, h, pid = env
    sup.put_reading("topo-race-release", age_seconds=1)
    first = sup.formal_run(c, h, pid, "topo-race-release")
    assert first.status_code == 200, first.text
    lock_key = f"clearing:period:{pid}:topo:topo-race-release"
    rows = c.get("/api/locks", headers=h).json()["items"]
    assert any(r["lock_key"] == lock_key and r["holder"] == "dispatcher" for r in rows)
    again = sup.formal_run(c, h, pid, "topo-race-release")
    assert again.status_code == 409
    rel = c.post("/api/locks/release", headers=h, json={"lock_key": lock_key})
    assert rel.status_code == 200 and rel.json()["released"] is True
    rerun = sup.formal_run(c, h, pid, "topo-race-release")
    assert rerun.status_code == 200, rerun.text
    assert sup.counts(pid)["formal_runs"] == 2


def test_race_script_drives_uvicorn(tmp_path):
    """脚本须能起真实服务并发对打；此处先做存在性与参数自检。"""
    proc = subprocess.run(
        [sys.executable, str(RACE_SCRIPT), "--help"],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},
    )
    assert proc.returncode == 0, proc.stderr
    assert "topology" in (proc.stdout + proc.stderr).lower()

"""gridclear-13 夹具：过期拓扑空桩仍出清成功 —— 路径甲。

口径（择甲，禁双轨）：
  空桩新鲜度校验与出清正式结果同事务写入；过期则整笔事务失败，
  clearing_runs / clearing_snapshots / settlement_entries 正式行零增，
  且不写任何影子演算草稿。

失败断言：
  * 过期拓扑下 formal 出清不得落 formal 行（run_mode='formal' 快照/结算零增）
  * 演算输入戳（stub_readings.topology_version）须与 formal 结果同行可断言
  * 空桩刷新后再次 formal 出清成功，结果行携带新版本戳
"""
import pytest
from fastapi.testclient import TestClient

import db as dbm
from app import app

import gcf13_support as sup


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


def test_stale_topology_formal_clearing_rejected_and_zero_formal_rows(env):
    c, h, pid = env
    stale = sup.put_reading("topo-stale-A", age_seconds=5400, ttl_seconds=900)
    before = sup.counts(pid)
    resp = sup.formal_run(c, h, pid, automatic_stamp(stale))
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert "拓扑" in detail and "过期" in detail
    after = sup.counts(pid)
    assert after["formal_runs"] == before["formal_runs"] == 0
    assert after["formal_snapshots"] == before["formal_snapshots"] == 0
    assert after["formal_settlements"] == before["formal_settlements"] == 0
    assert after["runs_total"] == 0, "过期输入不得落任何出清运行行（禁影子草稿双轨）"
    # 审计须留失败痕而非成功痕
    fails = sup.audit_for("出清失败：拓扑空桩过期")
    assert fails and f"period:{pid}" in fails[-1]["target"]
    assert not sup.audit_for("跑出清"), "过期输入不应写正式跑出清成功审计"


def test_formal_result_carries_topology_version_same_window(env):
    c, h, pid = env
    fresh = sup.put_reading("topo-fresh-B", age_seconds=5, ttl_seconds=900)
    resp = sup.formal_run(c, h, pid, automatic_stamp(fresh))
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run_id"]
    with dbm.connect() as conn:
        run = conn.execute(
            "SELECT * FROM clearing_runs WHERE id=?", (run_id,)
        ).fetchone()
        reading = conn.execute(
            "SELECT * FROM stub_readings WHERE id=?", (fresh["id"],)
        ).fetchone()
    assert run["run_mode"] == "formal"
    assert run["topology_version"] == reading["topology_version"] == "topo-fresh-B"
    assert run["topology_reading_id"] == fresh["id"]
    assert run["topology_synced_at"] == reading["synced_at"]
    # 结果返回体也须同窗可断言
    body = resp.json()
    assert body["topology_version"] == "topo-fresh-B"
    assert body["topology_input_stale"] is False


def test_stale_then_refreshed_topology_allows_formal(env):
    c, h, pid = env
    stale = sup.put_reading("topo-stale-C", age_seconds=3600)
    assert sup.formal_run(c, h, pid, automatic_stamp(stale)).status_code == 409
    assert sup.counts(pid)["formal_runs"] == 0
    fresh = sup.put_reading("topo-fresh-C", age_seconds=1)
    ok = sup.formal_run(c, h, pid, automatic_stamp(fresh))
    assert ok.status_code == 200, ok.text
    with dbm.connect() as conn:
        runs = conn.execute(
            "SELECT run_mode,topology_version FROM clearing_runs WHERE period_id=?",
            (pid,),
        ).fetchall()
    assert [dict(r) for r in runs] == [
        {"run_mode": "formal", "topology_version": "topo-fresh-C"}
    ]


def test_stub_status_endpoint_reports_freshness(env):
    c, h, pid = env
    sup.put_reading("topo-stale-D", age_seconds=7200, ttl_seconds=900)
    st = sup.stub_status(c, h)
    assert st.status_code == 200
    payload = st.json()
    assert payload["module"] == "cim_topology_bridge"
    assert payload["is_stale"] is True
    assert payload["topology_version"] == "topo-stale-D"
    assert payload["formal_clearing_allowed"] is False
    assert payload["age_seconds"] > payload["ttl_seconds"]
    fresh = sup.put_reading("topo-fresh-D", age_seconds=10)
    payload = sup.stub_status(c, h).json()
    assert payload["is_stale"] is False
    assert payload["topology_version"] == fresh["topology_version"]
    assert payload["formal_clearing_allowed"] is True


def test_refresh_endpoint_stamps_new_reading(env):
    c, h, pid = env
    sup.put_reading("topo-stale-E", age_seconds=4000)
    resp = c.post(
        "/api/stubs/cim_topology_bridge/refresh",
        headers=h,
        json={"topology_version": "topo-refreshed-E"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["topology_version"] == "topo-refreshed-E"
    assert payload["is_stale"] is False
    st = sup.stub_status(c, h).json()
    assert st["topology_version"] == "topo-refreshed-E"


def test_trial_run_still_allowed_with_stale_topology(env):
    """试算不算正式出清；过期空桩不得拦试算，但也不得落正式链。"""
    c, h, pid = env
    stale = sup.put_reading("topo-stale-F", age_seconds=5000)
    resp = sup.trial_run(c, h, pid, automatic_stamp(stale))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["persisted_formal_snapshot"] is False
    assert body["topology_input_stale"] is True
    cnt = sup.counts(pid)
    assert cnt["trial_runs"] == 1
    assert cnt["formal_runs"] == 0
    assert cnt["formal_snapshots"] == 0


def automatic_stamp(reading: dict) -> str:
    """测试把客户端读到的空桩版本回传；服务端仍须以库内读数为准。"""
    return reading["topology_version"]


def test_formal_settlement_rows_carry_snapshot_topology_version(env):
    """结算价来源须与封存快照同一拓扑版本，杜绝‘演算用旧桩、结算按新拓扑’。"""
    c, h, pid = env
    sup.put_reading("topo-settle-v1", age_seconds=2)
    run = sup.formal_run(c, h, pid, "topo-settle-v1")
    assert run.status_code == 200, run.text
    snap_id = run.json()["snapshot_id"]
    assert c.post(f"/api/snapshots/{snap_id}/seal", headers=h).status_code == 200
    post = c.post("/api/settlements/post_formal", headers=h, json={"period_id": pid})
    assert post.status_code == 200, post.text
    ledger = c.get("/api/settlements/ledger", headers=h).json()["items"]
    formal = [r for r in ledger if r["entry_kind"] == "formal" and r["period_id"] == pid]
    assert formal, "正式结算行须存在"
    for row in formal:
        assert row["snapshot_id"] == snap_id
        assert row["snapshot_topology_version"] == "topo-settle-v1"
        assert row["snapshot_topology_synced_at"] == run.json()["topology_synced_at"]
    # 快照 detail_json 内的拓扑戳与结果行一致
    with dbm.connect() as conn:
        snap = conn.execute(
            "SELECT detail_json FROM clearing_snapshots WHERE id=?", (snap_id,)
        ).fetchone()
    import json as _json

    detail = _json.loads(snap["detail_json"])
    assert detail["topology"]["topology_version"] == "topo-settle-v1"

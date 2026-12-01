"""gridclear-13 夹具：出清看板把过期桩映成新鲜假通（mirage）。

库表假绿与页面假通是两处：
  * 库表侧由 gc_f13_topo_stub.py 断言 formal 行零增；
  * 页面侧在此断言看板不得把过期空桩显示成新鲜放行。

失败断言：
  * /api/market/dashboard/{pid} 须透出拓扑空桩版本、同步时刻与新鲜度
  * 看板 HTML 须渲染“过期拓扑”告警且禁用正式出清按钮文案
  * 前端视图源码不得用布尔恒真把空桩当作已同步
"""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import db as dbm
from app import app

import gcf13_support as sup

ROOT = Path(__file__).resolve().parents[1]
VIEW = ROOT / "frontend" / "js" / "views" / "clearing_board.js"


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    sup.reset_db(tmp_path, monkeypatch)
    yield


@pytest.fixture()
def env():
    c = TestClient(app)
    h = sup.login(c)
    pid = sup.first_period(c, h)
    return c, h, pid


def test_dashboard_exposes_topology_freshness_when_stale(env):
    c, h, pid = env
    reading = sup.put_reading("topo-mirage-stale", age_seconds=6000, ttl_seconds=900)
    board = c.get(f"/api/market/dashboard/{pid}", headers=h).json()
    assert "topology" in board
    topo = board["topology"]
    assert topo["module"] == "cim_topology_bridge"
    assert topo["topology_version"] == "topo-mirage-stale"
    assert topo["synced_at"] == reading["synced_at"]
    assert topo["is_stale"] is True
    assert topo["formal_clearing_allowed"] is False
    assert topo["stale_reason"]


def test_dashboard_fresh_topology_allows_formal(env):
    c, h, pid = env
    sup.put_reading("topo-mirage-fresh", age_seconds=3)
    topo = c.get(f"/api/market/dashboard/{pid}", headers=h).json()["topology"]
    assert topo["is_stale"] is False
    assert topo["formal_clearing_allowed"] is True


def test_dashboard_flags_stale_even_after_successful_old_run(env):
    """历史 formal 运行不得让看板把当前过期空桩映成新鲜。"""
    c, h, pid = env
    fresh = sup.put_reading("topo-mirage-old-fresh", age_seconds=1)
    sup.close_gate(c, h, pid)
    ok = sup.formal_run(c, h, pid, fresh["topology_version"])
    assert ok.status_code == 200, ok.text
    # 空桩随后变旧（不回写新读数，只把同步时刻前移）
    with dbm.connect() as conn:
        conn.execute(
            "UPDATE stub_readings SET synced_at=? WHERE id=?",
            (
                sup.iso_utc(sup.utcnow() - __import__("datetime").timedelta(seconds=9000)),
                fresh["id"],
            ),
        )
        conn.commit()
    topo = c.get(f"/api/market/dashboard/{pid}", headers=h).json()["topology"]
    assert topo["is_stale"] is True
    assert topo["formal_clearing_allowed"] is False


def test_board_view_renders_topology_stale_guard():
    src = VIEW.read_text(encoding="utf-8")
    assert "topology" in src, "看板须绑定后端 topology 新鲜度"
    assert "is_stale" in src, "看板须按 is_stale 渲染过期告警"
    assert "过期" in src, "看板须出现‘过期’字样告警"
    assert "formal_clearing_allowed" in src, "正式出清按钮须受后端放行位约束"
    # 禁恒真假通：不得把空桩直接当作已同步
    assert "|| true" not in src
    assert "true)" not in src or "@click" in src


def test_board_view_disables_formal_button_when_stale(env):
    """静态视图须把 formal 按钮与后端放行位绑定，避免只改版本字。"""
    src = VIEW.read_text(encoding="utf-8")
    formal_btn_line = next(
        (ln for ln in src.splitlines() if "正式出清" in ln), None
    )
    assert formal_btn_line is not None
    assert "formal_clearing_allowed" in formal_btn_line or "topologyStale" in formal_btn_line
    assert ":disabled" in formal_btn_line or "disabled" in formal_btn_line


# ---- 五页联动：空桩桥 / 出清看板 / 结算流水 / 操作审计 / 申报曲线 ----
FIVE_VIEWS = {
    "clearing_board": ROOT / "frontend" / "js" / "views" / "clearing_board.js",
    "bid_curves": ROOT / "frontend" / "js" / "views" / "bid_curves.js",
    "settlement_ledger": ROOT / "frontend" / "js" / "views" / "settlement_ledger.js",
    "stubs": ROOT / "frontend" / "js" / "views" / "stubs_view.js",
    "audit": ROOT / "frontend" / "js" / "views" / "audit_view.js",
}


@pytest.mark.parametrize("name", sorted(FIVE_VIEWS))
def test_each_page_surfaces_topology(name):
    src = FIVE_VIEWS[name].read_text(encoding="utf-8")
    assert "topology" in src, f"{name} 页须读取后端 topology 新鲜度"


def test_pages_do_not_fake_green_on_stale():
    """页面假通：禁把 is_stale 反向写成常真/常假，也不得只改版本字。"""
    for name, path in FIVE_VIEWS.items():
        src = path.read_text(encoding="utf-8")
        assert "is_stale" in src, f"{name} 页须按 is_stale 分支渲染"
        # 不得出现 “is_stale === false || true” 之类把过期映成新鲜
        assert "|| true" not in src
        # 版本字须与新鲜度同屏，不能只有 topology_version 一处
        if "topology_version" in src:
            assert "is_stale" in src


def test_stub_status_never_reports_stale_as_fresh(env):
    c, h, pid = env
    sup.put_reading("topo-lie-guard", age_seconds=86400, ttl_seconds=60)
    st = sup.stub_status(c, h).json()
    assert st["is_stale"] is True
    assert st["formal_clearing_allowed"] is False
    assert "过期" in (st["stale_reason"] or "")

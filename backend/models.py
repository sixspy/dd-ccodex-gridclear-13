"""领域常量与骨架句（电力现货出清台）。"""
from __future__ import annotations

PRODUCT = "电力现货出清台"
DOMAIN = "其它垂类行业"
SUB_DOMAIN = "电力现货市场出清与结算"

SKELETON = (
    "交易日申报截止后须先封存边际出清快照，才能回写正式结算电量；"
    "未封存出清快照则正式结算电量零增；阻塞管理锁定后才能入账偏差考核。"
)

H3_CHOICES = {
    "settlement_path": (
        "未封存整笔拒写正式结算",
        "影子结算草案待封存后原子升正",
    ),
    "congestion_path": (
        "缺阻塞锁整笔拒写考核",
        "影子考核草案",
    ),
    "gate_path": (
        "未关闸禁跑正式出清",
        "只算试算出清不落正式快照",
    ),
    "topology_path": (
        "过期空桩整笔拒写正式出清",
        "影子演算草稿待空桩刷新后原子升正",
    ),
}

TABLES = [
    "market_days",
    "delivery_periods",
    "participants",
    "generating_units",
    "bid_segments",
    "gate_states",
    "clearing_runs",
    "clearing_snapshots",
    "settlement_entries",
    "stub_readings",
    "congestion_locks",
    "imbalance_assessments",
    "audit_logs",
    "change_history",
    "row_locks",
]

STUB_MODULES = ["scada_meter_bridge", "cim_topology_bridge"]
TOPOLOGY_STUB_MODULE = "cim_topology_bridge"
# gridclear-13 落库口径择甲：过期空桩整笔拒写正式出清，不设影子演算草稿双轨。
TOPOLOGY_STUB_WRITE_PATH = "甲"

ROLES = {
    "dispatcher": "出清调度",
    "trader": "申报员",
    "viewer": "只读",
}
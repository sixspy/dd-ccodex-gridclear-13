# 电力现货出清台（22-gridclear）

- **所属领域**：其它垂类行业  
- **子方向**：电力现货市场出清与结算  
- **端口**：`12540:8000`（`docker compose up -d --build`）

## 骨架一句话

交易日申报截止后须先封存边际出清快照，才能回写正式结算电量；未封存出清快照则正式结算电量零增；阻塞管理锁定后才能入账偏差考核。

## H3 备择写路径

| 链路 | 路径甲 | 路径乙 |
| --- | --- | --- |
| 出清快照→结算 | 未封存整笔拒写正式结算 | 影子结算草案待封存后原子升正 |
| 阻塞锁→偏差考核 | 缺阻塞锁整笔拒写考核 | 影子考核草案 |
| 闸门→出清演算 | 未关闸禁跑正式出清 | 试算出清不落正式封存链 |
| 拓扑空桩→出清演算 | 过期空桩整笔拒写正式出清（同事务校验新鲜度） | 影子演算草稿待空桩刷新后原子升正 |

## 账号

| 用户名 | 密码 | 角色 |
| --- | --- | --- |
| dispatcher | grid123 | 出清调度 |
| trader | bid123 | 申报员 |
| viewer | view123 | 只读 |

## 一键起栈

```bash
cd projects/22-gridclear
docker compose up -d --build
# 浏览器 http://127.0.0.1:12523
```

## 本地开发

```bash
cd projects/22-gridclear
pip install -r requirements.txt
python -m uvicorn app:app --app-dir backend --reload --port 8000
pytest
python scripts/count_loc.py
```

## gridclear-13 过期拓扑空桩禁算出清

线上症状：出清演算读取了过期的 CIM 拓扑桥接空桩读数，结算价却按新拓扑出。

本仓取**路径甲**（`TOPOLOGY_STUB_WRITE_PATH="甲"`，禁双轨）：

- 正式出清前核对 `stub_readings` 最新空桩版本与新鲜度（`synced_at + ttl_seconds`）；
  过期或客户端演算输入戳与库内版本不一致 → `409`，正式结果表零增。
- 新鲜度校验与 `clearing_runs` / `clearing_snapshots` 写入在同一
  `BEGIN IMMEDIATE` 事务内完成并二次复核；过期整笔回滚，不落影子草稿。
- 正式结果行携带 `topology_version` / `topology_reading_id` / `topology_synced_at`，
  空桩版本与出清结果同窗可断言。
- 空桩演算互斥（`clearing_run_locks`）另起：同一时段同一空桩版本只开一写口，
  争用败方只写审计「出清演算互斥失败」，正式结果栏禁写。

接口补充：

| 接口 | 说明 |
| --- | --- |
| `GET /api/stubs/cim_topology_bridge/status` | 空桩版本、同步时刻、新鲜度、正式出清放行位 |
| `POST /api/stubs/cim_topology_bridge/refresh` | 刷新空桩读数版本戳（调度席） |
| `GET /api/market/dashboard/{id}` | 新增 `topology` 字段，看板据此禁用正式出清 |
| `GET /api/settlements/ledger` | 正式行透出封存快照的 `snapshot_topology_version` |

并发双请求对打：

```bash
python scripts/race_gc_f13_topo_run.py          # 临时库 + 真实 uvicorn，一胜一败
```

回归夹具：`tests/gc_f13_topo_stub.py`（过期拒写/同窗戳/刷新后放行/试算）、
`tests/gc_f13_mirage_topo.py`（看板假通与五页联动）、
`tests/gc_f13_race_topo.py`（空桩演算互斥争用）。`pytest.ini` 已收录 `gc_f13_*.py`。

## 业务模块（后端）

`clearing_engine` · `gates_svc` · `clearing_svc` · `snapshots_svc` · `settlements_svc` · `congestion_svc` · `imbalance_svc` · `market_svc` · `audit_svc` · `locks_svc` · `stubs_scada` · `stubs_cim`

## 前端视图

出清看板 · 申报曲线 · 结算流水 · 阻塞锁 · 偏差考核 · 交易日历 · 机组 · 主体 · 空桩桥 · 操作审计
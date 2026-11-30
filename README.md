# 矿样化验封批台（oreassay）

## 领域

- **所属领域**：其它垂类行业
- **子方向**：露采化验交割
- **产品名**：矿样化验封批台
- **编号**：oreassay-06（闭批封样闸案）

## 业务骨架（一句话）

矿批取样后须先封样冻结，才能出具正式品位证并回写交割吨位；未封样则正式品位证与交割吨位零增；扣湿锁定后才能发运放行；矿批关闭后禁止新封样。

## 主链路（oreassay-06）

**矿批关闭后禁止新封样**。闭批章盖后样流止，正式样区零增；禁另开样票绕行，禁封样页闪绿代替拒写。

- 甲路径：closed 批正式封样/新样票整笔拒写回滚，拒封话术带批号与关闭时刻。
- 乙路径：闭批意图只许影子封样草案（`shadow_seals`），正式样区零改；重开批后原子升正，只可升正一次。
- 并发占位键固定「闭批封样互斥」，抢锁败方禁刷绿，争用痕 `lock_traces` 可复核。

## H3 写路径备择（出题用）

1. **封样→品位证**：未封样整笔拒写正式证 vs 只落影子品位草案待封样后原子升正  
2. **扣湿→交割吨**：缺扣湿锁整笔拒写交割吨 vs 影子吨位草案  
3. **退样复检**：同事务作废正式证并开复检 vs 影子作废草案  
4. **闭批封样**：关批后正式新封样整笔拒写 vs 影子封样草案待重开批后原子升正  

## 技术栈

FastAPI + Vue3 CDN SPA + SQLite，单服务 Docker 交付。

## 本地开发

```powershell
cd projects/21-oreassay
pip install -r requirements.txt
$env:PYTHONPATH="backend"
python -m uvicorn app:app --app-dir backend --reload --port 8000
```

浏览器打开 `http://127.0.0.1:12216/`。

## 测试

```powershell
cd projects/21-oreassay
$env:PYTHONPATH="backend"
python -m pytest
```

闭批封样闸三连红测（`pytest.ini` 已收 `feat_*.py`）：

- `tests/feat_lot_closed_seal.py` — 旁路红：关批后正式封样/新样票整笔拒写回滚；影子草案只落正式样区零改；重开升正。
- `tests/feat_lot_closed_board.py` — 总览红：闭批挡样不混可封齐套，矿批态×封样册跨表账实联检。
- `tests/feat_lot_closed_race.py` — 锁红：占位键「闭批封样互斥」双抢，败方零正式改、争用痕可复核。

互斥压测脚本：

```powershell
python scripts/race_lot_closed_seal.py
```

- 甲段自由双抢：每轮至多一方成，活跃影子草案唯一。
- 乙段他席占位双抢：持锁期间双方皆不得成，`lock_traces` 记 `contended`。

## Docker 一键起

```powershell
cd projects/21-oreassay
docker compose up -d --build
```

- 服务名：`oreassay`
- 端口：`12240:8000`
- 健康检查：`GET /api/health`

## 登录账号

| 用户 | 密码 | 角色 |
|------|------|------|
| admin | admin123 | 主任 |
| assayer | assay123 | 化验员 |
| viewer | viewer123 | 只读 |

## 后端模块

`auth`, `db`, `models`, `locks`, `policies`, `mine_svc`, `lots_svc`, `samples_svc`, `assays_svc`, `grades_svc`, `moisture_svc`, `settle_svc`, `rejects_svc`, `ship_svc`, `labs_svc`, `dashboard_svc`, `history_svc`, `audit_svc`, `stubs_svc`

## 前端视图

总览、矿山、矿批、封样、化验、品位证、扣湿、交割吨、退样复检、发运、化验台、沿革、空桩

## 主表

mines, ore_lots, sample_seals, shadow_seals, assay_runs, grade_certs, moisture_cuts, settle_tonnes, reject_reasays, ship_releases, lab_benches, audit_logs, lock_events, lock_holds, lock_traces, change_history

## 空桩（501）

- `satellite_grade_bridge` 卫星快检品位桥
- `customs_manifest_bridge` 海关舱单桥

## 行数自检

```powershell
python scripts/count_loc.py
```

业务源码（py+js+html+css，不含 scripts/vendor）须 ≥3000 行。
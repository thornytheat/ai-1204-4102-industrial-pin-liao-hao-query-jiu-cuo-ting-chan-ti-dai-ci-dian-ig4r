# 契约与数据规范（SPEC）

本文档定义 `b2b_part_normalizer` 的数据模型、模块间依赖方向、SQLite WAL 存储表结构、HTTP JSON 接口契约与故障降级语义。

## 1. 模块依赖拓扑（严格 DAG）

模块间仅允许引用相邻模块的公开契约（`contracts.py`）与服务门面（`service.py`），禁止穿透私有算法实现文件，不存在循环依赖：

1. `core`（基础设施层）：无业务模块依赖
2. `sku_code_cleaner` (M1) -> `core`
3. `alias_snapshot` (M3) -> `core`
4. `spec_unit_parser` (M2) -> `core`, `sku_code_cleaner.contracts`
5. `eol_substitute` (M4) -> `core`, `alias_snapshot.{contracts, service}`
6. `typo_corrector` (M5) -> `core`, `sku_code_cleaner.contracts`
7. `catalog_matcher` (M6) -> `core`, M1..M5 的 `{contracts, service}`
8. `norm_ledger` (M7) -> `core`, `alias_snapshot.contracts`, `catalog_matcher.contracts`

## 2. SQLite WAL 持久化模型

所有状态落盘至同一 SQLite WAL 数据库（`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`），词典快照同时通过临时文件 + `fsync` + `os.replace` 原子写入 JSON 归档与 `active_pointer.json` 指针文件：

- `dictionary_snapshots`：记录 `snapshot_id`、`version_tag`、`snapshot_hash` (SHA-256)、`file_path`、`is_active`、`published_at`、`activated_at`。
- `catalog_parts`：按 `(snapshot_id, canonical_sku)` 存储标准料号、品牌、品类、生命周期状态（`ACTIVE`/`EOL`）、优先级及 JSON 规格。
- `alias_entries`：按 `(snapshot_id, alias_code)` 及紧凑键索引 `idx_alias_compact(snapshot_id, alias_compact)` 存储非标别名映射。
- `eol_links`：存储有向停产替代边 `(snapshot_id, source_sku, target_sku, reason, compatibility_grade)`。
- `snapshot_switch_history`：记录每次快照激活与回滚的 `from_snapshot_id`、`to_snapshot_id`、哈希变更与操作人。
- `normalization_ledger`：追加写入每条查询的清洗结果、快照哈希、最终替代料号、替代跳数、路径、单位冲突计数与缓存命中标记。
- `snapshot_audit_events` & `reconciliation_runs`：记录快照切换/回滚审计事件与历史查询重放对账报告。

## 3. HTTP JSON 契约

### `POST /api/normalize`

请求体：

```json
{
  "raw_query": "料号: ＳＫＦ－６２０５／２Ｚ 轴承 OD52mm",
  "query_id": "Q-1001",
  "buyer_org": "plant-shanghai-01",
  "top_k": 5,
  "use_cache": true
}
```

成功响应（HTTP 200）：

```json
{
  "intent": {
    "query_id": "Q-1001",
    "cleaned_code": "SKF-6205-2Z",
    "snapshot_id": "mro-dict-2026.01-v1",
    "snapshot_hash": "<64-hex-sha256>",
    "status": "resolved",
    "resolved_sku": "SKF-6205-2Z",
    "terminal_sku": "SKF-6205-2Z",
    "confidence": 0.8921,
    "substitution_hops": 0,
    "substitution_path": ["SKF-6205-2Z"],
    "cycle_detected": false,
    "unit_conflicts": [],
    "cache_hit": false
  },
  "ledger_id": 1,
  "cache_stats": {
    "entries": 1,
    "hits": 0,
    "misses": 1,
    "epoch_invalidations": 0
  }
}
```

### `POST /api/snapshots/activate`

请求体：`{"snapshot_id": "mro-dict-2026.06-v2", "operator": "ops", "reason": "release", "reconcile": true}`。返回切换回执 `receipt`、审计事件 `audit_event` 及历史查询漂移对账 `reconciliation`。

### `POST /api/snapshots/rollback`

请求体：`{"target_snapshot_id": "mro-dict-2026.01-v1", "operator": "ops", "reason": "revert"}`（`target_snapshot_id` 可省略，默认回滚到切换历史中的上一激活版本）。

### `GET /api/ledger`

支持查询参数 `limit`、`snapshot_id`、`status`，返回 `summary`、`records` 与 `snapshot_events`。

## 4. 状态枚举与降级语义

| `status` | 含义 |
| --- | --- |
| `resolved` | 命中现行有效标准料号（`substitution_hops == 0`） |
| `substituted` | 命中停产料号并经有向替代链跳转至现行替代料号 |
| `degraded_cycle_detected` | 替代链路存在有向环，安全终止并输出完整环路径诊断 |
| `unmatched_zero_hit` | 无候选满足加权编辑距离与置信度门槛，返回空候选安全结构 |

# 工程深度与模块登记（DEPTH）

- 项目名称：`b2b_part_normalizer`（工业品 MRO 型号规格查询纠错、非标料号别名归并与停产替代词典切换服务）
- 领域：AI/ML - 搜索与推荐
- 运行形态：纯后端（Python 3.11 标准库 CLI + HTTP JSON API）
- 核心业务对象：采购员非标料号查询与 MRO 别名词典快照
- 核心业务产物：归一化标准料号意图与停产替代映射清单

## 功能模块

| 模块 | 子系统职责 | 公开接口与状态流转 | 核心源码 | 专属测试 |
| --- | --- | --- | --- | --- |
| M1 | 非标料号全角/破折号/斜杠/零宽清洗与字符偏移映射 | `SkuCodeCleanerService` 输出 `CleanedCodeResult` 与 `offset_map` | `src/b2b_part_normalizer/sku_code_cleaner/contracts.py` `src/b2b_part_normalizer/sku_code_cleaner/offset_normalizer.py` `src/b2b_part_normalizer/sku_code_cleaner/service.py` | `tests/test_sku_code_cleaner.py` |
| M2 | 螺纹、电压、径长、压力、公差及公英制规格解析与冲突仲裁 | `SpecUnitParserService` 输出 `ParsedSpecBundle` 与兼容度报告 | `src/b2b_part_normalizer/spec_unit_parser/contracts.py` `src/b2b_part_normalizer/spec_unit_parser/metric_arbitrator.py` `src/b2b_part_normalizer/spec_unit_parser/service.py` | `tests/test_spec_unit_parser.py` |
| M3 | SQLite WAL + 原子 JSON 别名词典快照注册、激活与回滚 | `AliasSnapshotService` 持久化不可变快照与活跃指针切换 | `src/b2b_part_normalizer/alias_snapshot/contracts.py` `src/b2b_part_normalizer/alias_snapshot/snapshot_registry.py` `src/b2b_part_normalizer/alias_snapshot/service.py` | `tests/test_alias_snapshot.py` |
| M4 | 停产料号有向替代图遍历、环检测与顺序无关等价归并 | `EolSubstituteService` 实时读取活跃快照图并输出替代跳数与诊断 | `src/b2b_part_normalizer/eol_substitute/contracts.py` `src/b2b_part_normalizer/eol_substitute/substitution_graph.py` `src/b2b_part_normalizer/eol_substitute/service.py` | `tests/test_eol_substitute.py` |
| M5 | OCR/键盘形近混淆矩阵加权 Damerau-Levenshtein 错字纠错 | `TypoCorrectorService` 返回带编辑脚本的候选或安全零命中结果 | `src/b2b_part_normalizer/typo_corrector/contracts.py` `src/b2b_part_normalizer/typo_corrector/weighted_edit.py` `src/b2b_part_normalizer/typo_corrector/service.py` | `tests/test_typo_corrector.py` |
| M6 | 料号+规格四路融合排序与快照哈希绑定缓存失效 | `CatalogMatcherService` 编排 M1..M5 生成 `NormalizationIntent` | `src/b2b_part_normalizer/catalog_matcher/contracts.py` `src/b2b_part_normalizer/catalog_matcher/fusion_ranker.py` `src/b2b_part_normalizer/catalog_matcher/service.py` | `tests/test_catalog_matcher.py` |
| M7 | SQLite WAL 归一化审计台账、快照事件追踪与回滚对账 | `NormLedgerService` 追加记账并在快照回滚时重放计算漂移差异 | `src/b2b_part_normalizer/norm_ledger/contracts.py` `src/b2b_part_normalizer/norm_ledger/wal_ledger.py` `src/b2b_part_normalizer/norm_ledger/service.py` | `tests/test_norm_ledger.py` |

## 工程深度与陷阱登记表

| 编号 | 场景与故障模式 | 处理机制 | 处理位置 | 验证测试 |
| --- | --- | --- | --- | --- |
| TRAP-19 | 采购询价同时包含冲突规格单位或重复物理维度（如 `电压:DC24V` 与 `AC220V`），直接覆盖会造成选型错配 | 按来源优先级（显式标注 > 国标代号 > 内联单位 > 英制换算）与起始跨度确定性仲裁，并输出 `UnitConflictRecord` 审计留痕 | `src/b2b_part_normalizer/spec_unit_parser/metric_arbitrator.py:344` | `tests/test_spec_unit_parser.py::TestSpecUnitParser::test_trap19_explicit_labeled_voltage_wins_conflict_arbitration` |
| TRAP-20 | 供应商脏数据在 EOL 停产替代链中引入环形引用（如 `V75 -> V80 -> V75`），朴素递归会导致死循环或栈溢出 | 在图巡检中采用三色 DFS 枚举全部有向环，在单料号遍历中维护路径访问集即时截断并返回 `degraded_cycle_detected` 与完整环路径 | `src/b2b_part_normalizer/eol_substitute/substitution_graph.py:100` | `tests/test_eol_substitute.py::TestEolSubstitute::test_trap20_cyclic_eol_chain_detected_without_infinite_loop` |
| TRAP-22 | 非标别名等价对按不同顺序归并时，依赖插入顺序的并查集容易选出不稳定的主料号 | 使用路径压缩并查集归并后，按 `(目录在册, ACTIVE状态, 优先级降序, 字典序)` 确定性选举规范代表，任意排列输入结果一致 | `src/b2b_part_normalizer/eol_substitute/substitution_graph.py:213` | `tests/test_eol_substitute.py::TestEolSubstitute::test_trap22_order_independent_equivalence_merging` |
| TRAP-43 | 未知料号、纯分隔符或空词表导致候选集为空时，直接取最高分或强行兜底会引发 `ValueError` 或严重误召回 | 在空查询、空词表及阈值过滤后显式守卫，返回 `status="unmatched_zero_hit"`、`best_candidate=None` 与明确 `fallback_reason` | `src/b2b_part_normalizer/typo_corrector/weighted_edit.py:136` | `tests/test_typo_corrector.py::TestTypoCorrector::test_trap43_zero_hit_unknown_code_returns_safe_unmatched_outcome` |
| TRAP-45 | 全角字符、零宽空格、重复破折号与前缀标签剔除后，归一化索引与原始字符串位置失配，无法高亮或回溯原文 | 逐字符记录 `CharOffsetSpan(norm_index, raw_start, raw_end, transform)` 并在前缀裁切时重编索引，支持精确反向投影回原串切片 | `src/b2b_part_normalizer/sku_code_cleaner/offset_normalizer.py:69` | `tests/test_sku_code_cleaner.py::TestSkuCodeCleaner::test_trap45_fullwidth_and_zero_width_offset_map_alignment` |
| TRAP-50 | 单靠型号字符相似度容易把电压或规格硬冲突的同系列料号排在首位（如 24VDC 误召回 220VAC 接触器） | 将精确别名、错字相似度、规格兼容度与品牌系列四路信号按 RRF 与线性加权融合，并对硬规格冲突施加显式罚分 | `src/b2b_part_normalizer/catalog_matcher/fusion_ranker.py:59` | `tests/test_catalog_matcher.py::TestCatalogMatcher::test_trap50_multichannel_fusion_penalizes_hard_voltage_mismatch` |
| TRAP-54 | 别名词典快照从 v1 切换至 v2 或回滚后，仅按查询串建键的缓存会继续吐出过期 EOL 替代目标 | 采用 `(query_key, active_snapshot_hash)` 复合键与纪元同步驱逐机制，快照哈希变更瞬间清空旧纪元条目并累计失效计数 | `src/b2b_part_normalizer/catalog_matcher/fusion_ranker.py:164` | `tests/test_catalog_matcher.py::TestCatalogMatcher::test_trap54_snapshot_hash_change_invalidates_normalization_cache` |

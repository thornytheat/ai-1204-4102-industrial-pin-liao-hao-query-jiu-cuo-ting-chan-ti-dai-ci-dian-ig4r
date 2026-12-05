> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# b2b_part_normalizer

工业品 MRO 型号规格查询纠错、非标料号别名归并与停产替代词典切换服务（纯 Python 3.11 标准库后端：CLI + HTTP JSON API）。

## 业务定位

- **所属领域**：AI/ML - 搜索与推荐
- **核心业务对象**：采购员非标料号查询与 MRO 别名词典快照
- **核心业务产物**：归一化标准料号意图与停产替代映射清单

工业 MRO 采购场景中，采购员录入的型号常夹杂全角字符、零宽空格、斜杠/破折号变体、OCR 形近错字（如 `O`/`0`、`I`/`1`）、冲突电压或公英制规格单位；同时上游原厂料号存在多跳停产（EOL）替代关系，词典版本切换后须即时失效旧缓存并对历史查询执行回滚对账。本服务围绕上述链路拆分为 7 个物理独立的领域子包，基于 SQLite WAL 与原子 JSON 快照持久化。

## 模块架构

```text
src/b2b_part_normalizer/
├── core/                  # SQLite WAL 连接、表结构、原子 JSON 写入与领域异常
├── sku_code_cleaner/      # M1: 全角/连字符/斜杠/零宽清洗与字符偏移映射
├── spec_unit_parser/      # M2: 螺纹/电压/径长/压力/公差解析与优先级冲突仲裁
├── alias_snapshot/        # M3: 不可变别名词典快照发布、原子切换与回滚
├── eol_substitute/        # M4: EOL 停产替代图遍历、环检测与顺序无关等价归并
├── typo_corrector/        # M5: 加权 Damerau-Levenshtein 形近错字纠错与零命中守卫
├── catalog_matcher/       # M6: 多路料号+规格融合排序与快照哈希缓存失效
├── norm_ledger/           # M7: SQLite WAL 归一化审计台账与回滚对账差异计算
├── api.py                 # 纯路由函数 route_request 与 ThreadingHTTPServer
└── cli.py                 # 结构化命令行入口 (demo / degraded / normalize / snapshot-switch / ledger)
```

## 快速运行

仅需 Python 3.11+（零第三方依赖，无需 `pip install`）：

```bash
# 运行全部单元测试与端到端集成测试
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v

# 运行正常业务演示（v1 归一化 -> 缓存命中 -> 切换 v2 多跳替代 -> 回滚对账）
PYTHONPATH=src python3 -m b2b_part_normalizer.cli demo

# 运行脏数据与降级场景（EOL 环检测、未知零命中料号、电压单位冲突、全角混合单位）
PYTHONPATH=src python3 -m b2b_part_normalizer.cli degraded

# 单条料号归一化
PYTHONPATH=src python3 -m b2b_part_normalizer.cli normalize --query "料号: ＳＫＦ－６２０５／２Ｚ OD52mm"

# 启动 HTTP JSON 服务（默认端口 8000，Compose 映射宿主机 18202）
PYTHONPATH=src python3 -m b2b_part_normalizer.api --host 0.0.0.0 --port 8000
```

## HTTP API 端点

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/healthz` | 服务存活检查、当前激活快照 ID 与 SHA-256 哈希 |
| `GET` | `/routes` | 查询全部可用端点及已发布词典快照清单 |
| `POST` | `/api/normalize` | 执行非标料号归一化、规格解析与 EOL 停产替代并记账 |
| `POST` | `/api/snapshots/activate` | 原子切换激活词典快照并触发缓存失效与差异对账 |
| `POST` | `/api/snapshots/rollback` | 回滚至上一版或指定词典快照并输出回滚对账报告 |
| `GET` | `/api/ledger` | 查询 SQLite WAL 归一化审计记录与快照切换事件 |

## 容器部署

```bash
docker compose up --build
curl -s http://127.0.0.1:18202/healthz
```

## 文档索引

- [契约与数据规范](docs/SPEC.md)
- [功能模块与工程深度登记](docs/DEPTH.md)

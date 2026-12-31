# dataNoodle 轻量化 AI 数据平台架构设计方案（V2.1）

> **核心定位（Cloud-Delegated Data Plane + AI Context & Quality Plane）**：
> - **数据面托管给云厂商（BYOL）**：对象存储、开放表格式、CDC 与弹性计算由云厂商（如阿里云 SelectDB/Doris、AWS Athena+S3+Glue 等）负责，全量业务数据不搬迁。
> - **开发期极致轻盈（零 Docker、内存 `< 200 MB`）**：上游使用本地 **DuckDB** 模拟云湖仓（OLAP）；平台应用元数据库使用 **SQLite（WAL 模式）**（OLTP，通过 SQLAlchemy 2.0 + Alembic 抽象）；向量检索与缓存默认使用轻量进程内实现（NumPy + TTLCache）。
> - **生产平滑切换（零代码改造）**：通过环境变量即可无缝切至 **PostgreSQL (`pgvector`) + Redis + 真实云湖仓 Connector**。
> - **四大核心 AI 能力**：① 对话查数 ② 业务需求分析并生成 SQL ③ 生成数据口径文档 ④ 异常指标自动归因分析，全部建立在 **双层元数据 + 数据质量门禁（AI Trust Gate）** 之上。

---

## 1. 四大核心能力与数据飞轮闭环

```mermaid
flowchart LR
    C3["3. 生成数据口径文档\n(SQL/表 -> 标准口径说明书)"] -->|审核发布反哺 L2 语义| HUB["dataNoodle 共享中枢\n双层元数据 + 质量门禁 + SQLGlot"]
    HUB --> C1["1. 对话查数\n(NL2Metric + 图表 + 质量徽章)"]
    HUB --> C2["2. 业务需求分析 & 生成 SQL\n(拆解 + 歧义澄清 + Dry-Run 校验)"]
    HUB --> C4["4. 异常指标自动归因\n(先排质量故障 + 多维贡献度下钻)"]
    C1 -->|点赞沉淀 Golden SQL / 纠错| HUB
    C2 -->|新交付 SQL 与血缘| C3
```

---

## 2. 总体架构全景图

```mermaid
flowchart TB
    subgraph UP["上游数据源 (OLAP Data Plane — 数据不搬迁)"]
        LocalDuck["本地开发/演示（默认）\nDuckDB Mock Lakehouse\n(demo_lakehouse.duckdb + 模拟电商表)"]
        CloudLH["生产云端托管湖仓（BYOL）\n阿里云 SelectDB·Doris / AWS Athena·Glue / PG·MySQL"]
    end

    subgraph CONN["1. 插件化连接器层 (按真云异步/分页/超时/方言标准设计)"]
        Adapters["BaseDataConnector\nCatalogHarvester · AsyncQueryExecutor · QualityProfiler"]
    end

    subgraph HUB["2. dataNoodle 共享中枢 (Python 3.12 + FastAPI)"]
        Meta["双层元数据中心\nL1 云端物理同步 + L2 业务语义/词典/枚举画像 + L4 审计与黄金SQL"]
        DQ["数据质量与可信门禁 (Quality & Trust Gate)\n下推探查 · 新鲜度/完整性/漂移 · 🟢🟡🔴 三态熔断"]
        SemGW["语义编译与安全查询网关\nYAML 语义模型 · SQLGlot 多方言编译/AST护栏 · EXPLAIN Dry-Run"]
        Store["可切换持久与检索层 (环境配置一键切换)\n本地: SQLite(WAL) + NumPy向量 + TTLCache\n生产: PostgreSQL(pgvector) + Redis"]
    end

    subgraph AI["3. 四大 AI 核心能力引擎"]
        A1["能力 1：对话查数\nChat-to-BI Agent"]
        A2["能力 2：业务需求分析 & 生成 SQL\nReq-to-SQL Copilot"]
        A3["能力 3：生成数据口径文档\nAuto Data Spec Engine"]
        A4["能力 4：异常指标自动归因\nAnomaly & RCA Engine"]
    end

    subgraph APP["4. 消费与开放层"]
        Web["dataNoodle Web Workbench (Next.js + Tailwind + ECharts + Monaco)\n对话查数 / SQL需求助手 / 口径文档库 / 归因看板 / 元数据与质量中心"]
        MCP["MCP Server & Open API\n供外部 Agent / IDE / 飞书·钉钉机器人安全调用"]
    end

    LocalDuck --> Adapters
    CloudLH --> Adapters

    Adapters -->|只读拉取 L1 元数据| Meta
    Adapters -->|SQL 下推质量探查| DQ
    Adapters <-->|受控 SQL 下推执行| SemGW

    Meta --- Store
    DQ --- Store
    SemGW --- Store
    DQ -->|Trust Gate 状态注入| SemGW

    Meta --> AI
    DQ --> AI
    SemGW <--> AI

    AI --> Web
    AI --> MCP
    Meta --> Web
    DQ --> Web
```

---

## 3. 本地极简 vs 生产扩展映射表

| 组件层 | 本地开发期（零 Docker） | 生产环境（改 `.env` 切换） | 抽象层保障 |
| :--- | :--- | :--- | :--- |
| **上游数据源（OLAP）** | 本地 `DuckDB`（`demo_lakehouse.duckdb`） | 阿里云 SelectDB/Doris、AWS Athena+Glue、MaxCompute 等 | 统一 `BaseDataConnector`（异步提交/轮询 + 分页 + 超时取消 + SQLGlot 方言标识） |
| **应用元数据库（OLTP）** | **SQLite (WAL 模式)**（`noodle_app.db`） | **PostgreSQL 16+** | 全部走 **SQLAlchemy 2.0 Async + Alembic** |
| **RAG 向量检索** | 轻量进程内 `NumPy` 余弦检索 | **pgvector**（PG HNSW 索引） | 统一 `VectorStore` 接口 |
| **查询与元数据缓存** | 进程内 `TTLCache` | **Redis** | 统一 `CacheBackend` 接口 |
| **LLM 服务** | OpenAI-Compatible API（DeepSeek / 通义千问 / OpenAI / Ollama） | 同左 | 统一 `LLMClient` 封装（支持 Structured Outputs） |

### 本地 DuckDB 开发防踩坑铁律
1. **禁止写 DuckDB 专属语法糖**：所有生成/下推 SQL 统一经 **SQLGlot** 校验并显式指定目标方言（`duckdb` / `doris` / `trino`）。
2. **遵守云端省钱规范**：质量探查与归因下钻必须**合并单次多列聚合 SQL** 且强制带**时间分区过滤**。
3. **DuckDB 只读挂载模拟上游**：`demo_lakehouse.duckdb` 对后端主进程以 `read_only=True` 打开，避免文件写锁冲突。

---

## 4. 双层元数据与数据质量门禁

### 4.1 四层元数据权责
- **L1 物理元数据（云端主控，平台只读同步）**：库/表/列/类型、分区键、原始注释、行数、最新更新时间。
- **L2 业务与语义元数据（`dataNoodle` 强管控）**：YAML 声明式指标模型、业务黑话词典、字段真实枚举 Top-N 画像、已认证数据口径文档。
- **L3 数据质量与可信度（`dataNoodle` 强管控）**：新鲜度 SLA、空值率、主键唯一性、行数/分布漂移、表级/指标级 **AI Trust Gate 状态**。
- **L4 交互与反馈元数据（`dataNoodle` 强管控）**：逻辑行列权限（RLS/CLS）、审计日志、Golden SQL、用户纠错记录。

### 4.2 三态 AI Trust Gate
- **🟢 Certified & Healthy**：规则全过且新鲜 → 正常供 AI 作答并展示认证徽章。
- **🟡 Warning / Stale**：上游延迟或次要字段异常 → 放行但向 LLM 与 UI 强制注入风险提示。
- **🔴 Blocked / Corrupted**：主键大面积重复或当日断流 → **熔断阻断自动查数**；在归因中直接定性为数据质量故障。

---

## 5. 四大核心 AI 能力设计

1. **能力一：对话查数（Chat-to-BI Agent）**
   - 混合检索 L2 语义/枚举画像/Golden SQL → 过 L3 Trust Gate → 优先 NL2Metric（结构化意图经 SQLGlot 确定性编译），否则沙箱 SQL 兜底（AST 护栏 + 最多 2 轮自修复） → 输出结论 + ECharts 配置 + 透明口径与 SQL。
2. **能力二：业务需求分析并生成 SQL（Req-to-SQL Copilot）**
   - 需求拆解 → 寻表与 Join 路径规划 → 对模糊口径发起多轮澄清反问 → 生成多段 CTE 规范 SQL / dbt 模型 → 执行 SQLGlot 静态检查 + 云端 `EXPLAIN` Dry-Run + `LIMIT 10` 样例试跑。
3. **能力三：生成数据口径文档（Auto Data Spec Generator）**
   - SQLGlot AST 精确提取来源表、血缘、过滤/剔除规则与聚合公式 + LLM 生成结构化《数据口径说明书》（Markdown）；支持表级资产自动建档、SQL 变更口径 Diff，人工审核认证后自动反哺 L2 语义层。
4. **能力四：异常指标自动归因分析（Metric Anomaly & RCA Engine）**
   - 时序异常定性 → **优先排查 L3 数据质量故障（先排数，再查业）** → 确定性 Python 多维下钻算法（可加指标做贡献度/Adtributor 拆解；比率指标先拆分子分母再拆组内/结构效应） → LLM 综合输出《异常归因分析报告》与瀑布图数据。

---

## 6. Monorepo 工程目录结构

```text
dataNoodle/
├── README.md
├── Makefile
├── .env.example
├── docs/
│   └── architecture.md
├── data/                            # 本地数据目录（.gitignore 忽略）
│   ├── demo_lakehouse.duckdb        # 模拟上游云湖仓
│   └── noodle_app.db                # 平台应用元数据库（SQLite WAL）
├── semantic_models/                 # Git 管理的声明式语义模型 & 词典 YAML
├── scripts/
│   └── seed_demo_lakehouse.py       # 生成模拟电商数据 + 一键注入质量故障/业务波动
├── backend/                         # Python 3.12 + FastAPI
│   ├── pyproject.toml
│   ├── alembic/
│   └── app/
│       ├── main.py
│       ├── core/                    # Config、SQLAlchemy Async DB、Cache、VectorStore、LLMClient
│       ├── models/                  # ORM 模型
│       ├── connectors/              # BaseDataConnector + duckdb_mock / doris / athena
│       ├── metadata/                # L1 同步器、L2 语义与画像、混合检索
│       ├── quality/                 # 规则引擎、下推探查、AI 推荐规则、Trust Gate
│       ├── sql_engine/              # SQLGlot 编译、AST 血缘抽取、安全护栏、Dry-Run
│       ├── agents/
│       │   ├── chat_bi/             # 能力 1：对话查数
│       │   ├── req_to_sql/          # 能力 2：业务需求分析与 SQL 生成
│       │   ├── doc_gen/             # 能力 3：数据口径文档生成与 Diff
│       │   └── rca/                 # 能力 4：异常指标自动归因
│       ├── mcp/                     # MCP Server
│       └── api/v1/
└── frontend/                        # Next.js + TypeScript + Tailwind + ECharts + Monaco
    ├── package.json
    └── src/app/
        ├── chat/
        ├── sql-copilot/
        ├── docs-center/
        ├── anomaly-rca/
        └── governance/
```

---

## 7. 分阶段实施路线图

- **Phase 1（1~1.5 周）**：极简底座（SQLite + Alembic）+ `DuckDBMockConnector` + 模拟数据/故障注入脚本 + L1 元数据同步 + L3 下推质量探查与 AI Trust Gate。
- **Phase 2（1.5~2 周）**：YAML 语义模型 + SQLGlot 编译器/AST 护栏 + **能力 1（对话查数）** + **能力 3（生成数据口径文档并反哺 L2）**。
- **Phase 3（1.5~2 周）**：**能力 2（业务需求分析与 SQL 生成 Copilot，含澄清反问与 Dry-Run）** + Next.js 工作台联调。
- **Phase 4（1.5~2 周）**：**能力 4（异常指标自动归因：质量排障 + 多维贡献度下钻）** + **MCP Server** + 真实云湖仓连接器联调验证。

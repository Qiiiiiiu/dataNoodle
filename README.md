# dataNoodle

**轻量化云原生 AI 数据上下文、质量门禁与智能分析平台**（Cloud-Delegated Data Plane + AI Context & Quality Plane）。

将底层存储、开放湖格式、CDC 同步与弹性计算托管给云厂商（BYOL），`dataNoodle` 专注双层元数据治理、数据质量可信门禁（AI Trust Gate）以及四大核心 AI 能力：

1. **对话查数（Chat-to-BI）**：基于语义层与质量门禁的受控自然语言查数与自动可视化
2. **业务需求分析并生成 SQL（Req-to-SQL Copilot）**：需求拆解、口径歧义反问、规范 CTE SQL 生成与 Dry-Run 校验
3. **生成数据口径文档（Auto Data Spec）**：SQLGlot AST 精确解析 + LLM 产出标准化口径说明书与变更 Diff，认证后反哺语义层
4. **异常指标自动归因分析（Anomaly & RCA）**：先排数据质量故障，再用确定性多维下钻算法定位业务根因

## 技术架构

- **本地开发（零 Docker）**：上游模拟湖仓 `DuckDB` + 平台应用库 `SQLite (WAL)` + 进程内向量检索与缓存
- **生产部署（配置一键切换）**：`PostgreSQL (pgvector)` + `Redis` + 真实云端湖仓连接器（阿里云 SelectDB/Doris、AWS Athena+Glue 等）
- **开发技术栈**：Python 3.12 (`FastAPI`, `SQLAlchemy 2.0`, `SQLGlot`, `DuckDB`, `MCP`) + Next.js (`TypeScript`, `Tailwind`, `ECharts`, `Monaco`)

详见完整架构设计文档：[docs/architecture.md](docs/architecture.md)

**轻量化云原生 AI 数据上下文、质量门禁与智能分析平台**（Cloud-Delegated Data Plane + AI Context & Quality Plane）。

将底层存储、开放湖格式、CDC 同步与弹性计算托管给云厂商（BYOL），`dataNoodle` 专注双层元数据治理、数据质量可信门禁（AI Trust Gate）以及四大核心 AI 能力：

1. **对话查数（Chat-to-BI）**：基于语义层与质量门禁的受控自然语言查数与自动可视化
2. **业务需求分析并生成 SQL（Req-to-SQL Copilot）**：需求拆解、口径歧义反问、规范 CTE SQL 生成与 Dry-Run 校验
3. **生成数据口径文档（Auto Data Spec）**：SQLGlot AST 精确解析 + LLM 产出标准化口径说明书与变更 Diff，认证后反哺语义层
4. **异常指标自动归因分析（Anomaly & RCA）**：先排数据质量故障，再用确定性多维下钻算法定位业务根因

## 技术架构

- **本地开发（零 Docker）**：上游模拟湖仓 `DuckDB` + 平台应用库 `SQLite (WAL)` + 进程内向量检索与缓存
- **生产部署（配置一键切换）**：`PostgreSQL (pgvector)` + `Redis` + 真实云端湖仓连接器（阿里云 SelectDB/Doris、AWS Athena+Glue 等）
- **开发技术栈**：Python 3.12 (`FastAPI`, `SQLAlchemy 2.0`, `SQLGlot`, `DuckDB`, `MCP`) + Next.js (`TypeScript`, `Tailwind`, `ECharts`, `Monaco`)

详见完整架构设计文档：[docs/architecture.md](docs/architecture.md)

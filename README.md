# Text-to-cypher 地质灾害知识图谱自然语言查询服务

面向地质灾害概念知识图谱的自然语言查询服务。用户提交中文问题，服务结合业务 Schema、语义检索得到的 Question–Cypher 样例与实体候选，由大模型生成只读 Cypher，经安全校验后在 Neo4j 执行，返回生成语句与查询记录。

本地入口：启动服务后打开 [Swagger 接口文档](http://127.0.0.1:8000/docs) · [健康检查](http://127.0.0.1:8000/health) · [就绪检查](http://127.0.0.1:8000/ready)。

## 目录

- [背景与价值](#背景与价值)
- [数据集与输入文件](#数据集与输入文件)
- [整体技术架构](#整体技术架构)
- [查询链路说明](#查询链路说明)
- [核心模块说明](#核心模块说明)
- [快速启动](#快速启动)
- [接口说明](#接口说明)
- [效果说明](#效果说明)
- [安全边界](#安全边界)
- [引用与声明](#引用与声明)

## 背景与价值

地质灾害知识图谱包含灾害分类、形成机理、孕灾环境、监测方法、防治措施等概念及其关系。业务人员希望用自然语言直接提问，而不必了解 Cypher 语法与图结构。直接让大模型自由生成 Cypher 会带来三类问题：

- **Schema 幻觉**：模型虚构节点标签、关系类型或属性字段。
- **语义漂移**：问题与图谱实际结构不匹配时生成“看起来合理”但错误的查询。
- **写操作风险**：模型输出包含修改语句或过程调用。

本服务通过**「业务 Schema 约束 + 样例与实体语义召回 + 主备模型切换 + 只读校验 + 单次纠错」**的工程方案，在保留自由 Cypher 表达能力的同时约束模型输出范围，所有查询均为只读并带有 `LIMIT`。

### 核心特性

- **双路语义召回**：基于 bge-m3 + ChromaDB 分别检索 Question–Cypher 相似样例与实体词典候选，作为生成 Prompt 的上下文。
- **业务 Schema 优先**：`business_schema.md` 与 `schema_hints.json` 明确图谱边界、标签模型、关系方向与查询规则，冲突时以业务 Schema 为准。
- **主备模型自动切换**：主模型异常时自动切换 `BACKUP_OPENAI_*` 备用模型，响应中返回 `fallback_used`、实际使用的 `model` 与 `thinking_mode`。
- **只读安全校验**：执行前拒绝写操作与 `CALL` 过程调用；代码校验与 Neo4j 只读账号互为两层独立保护。
- **单次纠错重试**：Neo4j 拒绝生成的 Cypher 时，携带原始错误、失败语句与检索上下文纠错一次。
- **全量查询日志**：每次请求记录 `request_id`、问题、Cypher、模型、耗时与执行结果，支持排查与回归。

## 数据集与输入文件

本服务不建图、不导入数据，只查询已有 Neo4j 图谱。仓库 `data/input/` 下维护三类业务输入（均不包含密钥与私有数据）：

| 文件 | 说明 |
| --- | --- |
| `data/input/business_schema.md` | 中文业务 Schema：图谱范围、节点标签模型、关系类型与方向、属性说明 |
| `data/input/schema_hints.json` | 业务语义补充：易混淆标签/关系解释、领域术语映射 |
| `data/input/cypher_examples.jsonl` | 经业务 Schema 与 Neo4j 验证的 Question–Cypher 标准样例，使用 `__PROJECT_KEY__` 模板占位 |

### 样例数据规范

`cypher_examples.jsonl` 每行一条独立 JSON：

```json
{"question":"滑坡有哪些直接分类？","cypher":"MATCH (child:Hazard)-[:`属于`]->(parent:Hazard) WHERE parent.name = '滑坡' RETURN child.entity_id, child.name LIMIT 100"}
```

- `question` 用于生成向量，`cypher` 作为 ChromaDB metadata 保存。
- 样例必须只读、带 `RETURN` 与 `LIMIT`、禁止 `RETURN *`，且只能使用实时 Neo4j 中存在的标签、关系和属性。
- 新增或修改样例后需重新执行 `scripts/seed_chromadb.py --sync` 同步向量库。
- 完整规范见 [docs/question-cypher-sample-guide.md](docs/question-cypher-sample-guide.md)。

### 不提交的文件

以下内容已在 `.gitignore` 中忽略，仅保留在本地或部署环境：

```text
.env                          # 数据库密码与模型 API Key
chromadb_data/                # 本地 ChromaDB 向量索引（由 seed_chromadb.py 生成）
log/                          # 运行日志与 Cypher CSV 记录
.venv/                        # 虚拟环境
data/input/entity_dict.jsonl  # 本地实体词典（按需自行准备）
```

## 整体技术架构

系统采用单体 FastAPI 服务 + 外部 Neo4j / LLM / Embedding 服务的部署形态：

```text
Text-to-cypher/
├── .gitignore                                # 忽略虚拟环境、本地索引、日志与密钥
├── README.md                                 # 项目主页文档
├── ENVIRONMENT.md                            # 环境变量与配置说明
├── DOCKER_RUNBOOK.md                         # Docker 部署与模型测试手册
├── Dockerfile                                # API 镜像（uv 安装依赖）
├── docker-compose.yml                        # 单 API 服务编排，挂载 data / chromadb_data / log
├── pyproject.toml / uv.lock                  # 依赖清单与锁定
├── data/input/
│   ├── business_schema.md                    # 中文业务 Schema
│   ├── cypher_examples.jsonl                 # Question–Cypher 样例
│   └── schema_hints.json                     # 业务语义提示
├── docs/
│   ├── error-fallback-mechanism.md           # 异常处理、降级与重试说明
│   ├── prompt-versions.md                    # Cypher Prompt 版本记录
│   └── question-cypher-sample-guide.md       # 样例准备规范
├── scripts/
│   ├── run-dev.sh                            # 开发启动（热重载）
│   ├── run-prod.sh                           # 生产启动
│   ├── deploy.sh                             # Docker 一键构建、启动并等待 /ready
│   ├── seed_chromadb.py                      # 同步样例与实体词典到 ChromaDB
│   └── test-models.sh                        # 模型与 Embedding 连通性冒烟测试
├── src/
│   ├── api_server.py                         # FastAPI 入口与路由
│   ├── config.py                             # 环境变量、Prompt 模板与校验
│   ├── graph_cypher_service.py               # 生成、校验、执行、纠错主链路
│   ├── embedding_retriever.py                # ChromaDB / 内存双后端向量检索
│   ├── cypher_logger.py                      # Cypher 执行 CSV 日志与轮转
│   ├── logger.py                             # 应用日志配置
│   └── utils.py                              # 路径与环境工具
└── tests/
    └── test_graph_cypher_endpoint.py         # 单元测试（模拟 LLM 与 Neo4j）
```

## 查询链路说明

```text
用户问题
  → 问题向量化
  → Question–Cypher 样例检索 + 实体词典检索
  → 业务 Schema / schema hints / 样例 / 实体候选 组装 Prompt
  → 主模型生成 Cypher
  → 只读安全校验
  → Neo4j 执行
      ├─ 成功 → 返回 cypher + records
      └─ 数据库报错 → 携带错误信息纠错一次 → 再校验 → 再执行
```

### 上下文组装

- **业务 Schema**：来自 `business_schema.md`，优先级最高，定义标签、关系方向、项目隔离与返回规则。
- **Schema hints**：来自 `schema_hints.json`，补充术语映射与易混淆概念。
- **历史样例**：向量检索 Top-K 相似 Question–Cypher，模板占位符 `__PROJECT_KEY__` 在运行时替换为 `GRAPH_PROJECT_KEY`。
- **实体候选**：实体词典向量检索结果，提供 `canonical_name`、`entity_id`、`label` 等用于精确匹配。

### 降级与纠错

- 样例检索或实体检索失败时记录告警并继续，使用剩余上下文调用模型。
- 主模型失败时切换备用模型（若已配置）；数据库执行错误不走模型切换，而是进入单次纠错。
- 完整策略见 [docs/error-fallback-mechanism.md](docs/error-fallback-mechanism.md)。

## 核心模块说明

| 模块路径 | 核心职责 |
| --- | --- |
| `src/api_server.py` | FastAPI 应用、请求校验、`/api/ask` 与运维接口 |
| `src/graph_cypher_service.py` | 单例服务：组装 Prompt、调用主备模型、只读校验、执行、纠错与日志 |
| `src/embedding_retriever.py` | Embedding 客户端与样例/实体两类检索器，支持 ChromaDB 与内存后端 |
| `src/cypher_logger.py` | 每次生成的 Cypher 写入按日轮转 CSV（问题、模型、结果、耗时） |
| `src/config.py` | 环境变量加载、必填项校验、生成与纠错 Prompt 模板 |
| `src/logger.py` | 应用日志初始化与滚动备份 |
| `scripts/seed_chromadb.py` | 将 `cypher_examples.jsonl` 与实体词典同步至 ChromaDB |
| `scripts/deploy.sh` | Docker 构建、启动与就绪检查 |
| `scripts/test-models.sh` | 候选模型、备用模型与 Embedding 接口连通性测试 |

## 快速启动

技术栈：Python 3.12、FastAPI、Neo4j 5.x、langchain-neo4j、ChromaDB、bge-m3（OpenAI 兼容 Embedding）、OpenAI 兼容 LLM、uv。

### 方式一：本地 uv 启动

```bash
cp .env.example .env      # 填写 Neo4j 与模型配置
uv sync
uv run python scripts/seed_chromadb.py --target all --sync
uv run uvicorn src.api_server:app --reload
```

或使用脚本：

```bash
./scripts/run-dev.sh      # 开发模式，默认 8000 端口
./scripts/run-prod.sh     # 生产模式
```

环境变量完整说明见 [ENVIRONMENT.md](ENVIRONMENT.md)。

### 方式二：Docker Compose 部署

`docker-compose.yml` 只启动 API，不创建新的 Neo4j，通过 `.env` 连接现有数据库：

```bash
docker compose up -d --build --wait
docker compose ps
docker compose logs -f app
```

首次或样例变更后同步向量库：

```bash
docker compose run --rm --no-deps app \
  python scripts/seed_chromadb.py --target all --sync
```

服务器一键部署（首次部署前仍需准备 `.env`）：

```bash
chmod +x scripts/deploy.sh
./scripts/deploy.sh
```

完整运维命令见 [DOCKER_RUNBOOK.md](DOCKER_RUNBOOK.md)。若 Neo4j 运行在宿主机，容器内 `DB_URL` 不能使用 `localhost`，macOS/Windows 通常应配置为 `bolt://host.docker.internal:7687`。

### 环境变量速览

| 分组 | 变量 | 说明 |
| --- | --- | --- |
| Neo4j | `DB_URL` `DB_USER` `DB_PASSWORD` `DB_NAME` | 只读账号连接信息 |
| Neo4j | `GRAPH_PROJECT_KEY` | 项目隔离标识，替换样例中的 `__PROJECT_KEY__` |
| Neo4j | `NEO4J_QUERY_TIMEOUT_SECONDS` `NEO4J_RESULT_LIMIT` | 查询超时与最大返回记录数 |
| 主模型 | `OPENAI_API_NAME` `OPENAI_API_KEY` `OPENAI_API_BASE` `OPENAI_THINKING_MODE` | 固定主模型配置 |
| 备用模型 | `BACKUP_OPENAI_*` | 主模型失败时自动切换，可选 |
| Embedding | `EMBED_BASE_URL` `EMBED_API_KEY` `EMBED_MODEL_NAME` `EMBEDDING_DIM` | bge-m3 向量服务 |
| 检索 | `RETRIEVER_BACKEND` `CHROMADB_PATH` `CHROMADB_COLLECTION` `CHROMADB_ENTITY_COLLECTION` | 向量后端与集合 |
| 检索 | `EMBED_RETRIEVAL_TOP_K` `EMBED_RETRIEVAL_MIN_SCORE` `ENTITY_RETRIEVAL_TOP_K` | 召回数量与阈值 |
| 业务 | `SCHEMA_HINTS_PATH` `BUSINESS_SCHEMA_PATH` `CYPHER_PROMPT_VERSION` | Schema 与 Prompt 版本 |
| 服务 | `MAX_QUERY_LENGTH` `HOST` `PORT` `LOG_DIR` `LOG_BACKUP_DAYS` | 服务与日志配置 |

## 接口说明

### `POST /api/ask`

请求：

```json
{
  "query": "滑坡有哪些直接分类？",
  "session_id": "optional-client-id"
}
```

- `query`：必填，用户自然语言问题。
- `session_id`：可选，仅为客户端兼容保留，当前服务为无状态查询。

响应核心字段：

```json
{
  "request_id": "...",
  "question": "滑坡有哪些直接分类？",
  "model": "qwen3.5-27b",
  "thinking_mode": "omit",
  "fallback_used": false,
  "retrieved_examples": [],
  "retrieved_entities": [],
  "retry_used": false,
  "initial_cypher": null,
  "initial_query_error": null,
  "cypher": "MATCH ... RETURN ... LIMIT 100",
  "records": [],
  "duration_ms": 120.5
}
```

- `cypher`：实际执行的 Cypher；`records`：Neo4j 原始查询记录，字段由 `RETURN` 子句决定。
- `initial_cypher` / `initial_query_error`：发生纠错时记录首次生成的语句与错误。
- 参数校验失败返回 422，Cypher 被安全校验拒绝返回 400，执行失败返回 500 并附 `request_id`。

调用示例：

```bash
curl -sS -X POST http://127.0.0.1:8000/api/ask \
  -H "Content-Type: application/json" \
  -d '{"query":"哪些因素可能诱发滑坡？"}' | python3 -m json.tool --no-ensure-ascii
```

### 运维接口

| 接口 | 说明 |
| --- | --- |
| `GET /health` | API 进程存活检查 |
| `GET /ready` | Neo4j、模型与检索器就绪检查，返回模型、Prompt 版本、样例与实体数量 |
| `GET /api/schema` | 返回当前加载的 Neo4j Schema |
| `GET /docs` | FastAPI Swagger 页面 |

## 效果说明

- **能力范围**：支持概念定义、直接/多级分类、正反向关系、条件查询、模块查询、属性投影、聚合统计与排序查询；当前图谱不包含具体灾害事件、行政地点、发生时间与监测观测值。
- **返回形态**：返回 LLM 生成并执行的 Cypher 与 Neo4j 原始记录，尚未统一转换为三元组或结构化 Record。
- **可观测性**：每次查询写入 `log/cypher_generation/YYYY-MM-DD.csv`，包含时间、`request_id`、问题、Cypher、模型、是否成功、错误信息与耗时。
- **自动化回归**：`tests/test_graph_cypher_endpoint.py` 覆盖接口返回、只读校验、样例与 Schema 边界、Prompt 渲染、Markdown 代码块清理及单次纠错；测试使用模拟服务，不消耗模型额度，也不依赖真实 Neo4j：

```bash
uv run python -m unittest discover -s tests -v
```

## 安全边界

- Neo4j 必须优先使用只读账号；代码校验不能替代数据库权限。
- 服务拒绝 `CREATE`、`MERGE`、`DELETE`、`DETACH`、`SET`、`REMOVE`、`DROP`、`LOAD CSV`、`FOREACH`、`GRANT`、`DENY`、`REVOKE` 等写操作。
- 服务拒绝 LLM 生成的 `CALL` 过程调用。
- 查询有超时和最大结果数量限制。
- 服务只接受自然语言问题，不提供任意 Cypher 执行接口。
- 所有密钥只放在 `.env`，不写入源码、日志或 Git。

## 引用与声明

- 数据与业务背景：地质灾害概念知识图谱（`business_schema.md` 定义范围内）。
- 模型与 Embedding 服务：通过 OpenAI 兼容接口调用，默认配置见 `.env.example`，不包含真实密钥。
- 本服务输出仅供知识检索辅助参考，不构成地质灾害监测预警或工程决策依据。

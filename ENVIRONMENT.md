# 环境与配置

本文档只描述当前自然语言查询服务所需的运行环境，不包含前端和图谱构建流程。

## 1. 环境要求

| 组件 | 要求 | 用途 |
|---|---|---|
| macOS/Linux | 可运行 Python 服务 | 开发与部署环境 |
| Python | 3.12 或更高 | FastAPI 和 LangChain 运行时 |
| uv | 当前稳定版本 | Python、虚拟环境和依赖管理 |
| Neo4j | Neo4j 5.x，已有业务图谱 | Schema 读取和 Cypher 查询 |
| LLM API | OpenAI 兼容接口 | 自然语言生成 Cypher |

当前项目不需要全局安装 Python 包，也不需要手动激活虚拟环境。统一通过 `uv run` 使用项目目录下的 `.venv`。

## 2. 安装依赖

```bash
cd /Users/zhangqiaoer/RagProjects/text-to-cypher
uv sync
```

验证项目 Python：

```bash
uv run python --version
```

验证核心依赖：

```bash
uv run python -c "import fastapi, langchain_neo4j, neo4j; print('dependencies ok')"
```

不要在其他项目的虚拟环境（例如 `graphrag`）中直接运行本项目源码。推荐始终使用：

```bash
uv run python ...
```

## 3. 创建配置文件

```bash
cp .env.example .env
```

`.env` 包含数据库密码和模型 API Key，不应提交到 Git，也不要粘贴到日志或聊天中。

### DeepSeek 示例

```env
DB_URL=bolt://localhost:7687
DB_NAME=neo4j
DB_USER=neo4j_readonly
DB_PASSWORD=replace_with_password

OPENAI_API_BASE_URL=https://api.deepseek.com
OPENAI_API_KEY=replace_with_deepseek_api_key
OPENAI_API_MODEL=deepseek-v4-flash

SCHEMA_HINTS_PATH=data/input/schema_hints.json

MAX_QUERY_LENGTH=10000
NEO4J_QUERY_TIMEOUT_SECONDS=10
NEO4J_RESULT_LIMIT=100

CORS_ALLOWED_ORIGINS=http://localhost:5173,http://localhost:8000
CORS_ALLOW_CREDENTIALS=false
```

DeepSeek 使用 OpenAI 兼容协议，所以代码仍通过 `ChatOpenAI` 调用，不需要单独的 DeepSeek Python SDK。

## 4. 环境变量说明

### Neo4j

| 变量 | 必填 | 默认值 | 说明 |
|---|---:|---|---|
| `DB_URL` | 是 | 无 | Bolt 地址，例如 `bolt://localhost:7687` |
| `DB_NAME` | 否 | `neo4j` | Neo4j 数据库名称 |
| `DB_USER` | 否 | `neo4j` | 数据库用户，生产环境应使用只读用户 |
| `DB_PASSWORD` | 是 | 无 | 数据库密码 |
| `NEO4J_QUERY_TIMEOUT_SECONDS` | 否 | `10` | 单次 Neo4j 查询超时秒数 |
| `NEO4J_RESULT_LIMIT` | 否 | `100` | Chain 截取的最大查询记录数 |

### 模型 API

| 变量 | 必填 | 默认值 | 说明 |
|---|---:|---|---|
| `OPENAI_API_BASE_URL` | 否 | `https://api.openai.com/v1` | OpenAI 兼容接口地址 |
| `OPENAI_API_KEY` | 是 | 无 | 模型服务 API Key |
| `OPENAI_API_MODEL` | 是 | 无 | 模型名称 |

变量名称保留 `OPENAI_*` 是因为服务使用 OpenAI 兼容客户端；配置 DeepSeek 地址和 Key 后，实际请求会发送给 DeepSeek。

### 服务配置

| 变量 | 必填 | 默认值 | 说明 |
|---|---:|---|---|
| `SCHEMA_HINTS_PATH` | 否 | `data/input/schema_hints.json` | 地灾业务提示 JSON；留空可禁用 |
| `MAX_QUERY_LENGTH` | 否 | `10000` | 自然语言问题最大字符数 |
| `CORS_ALLOWED_ORIGINS` | 否 | 本地开发地址 | 允许跨域访问的来源，逗号分隔 |
| `CORS_ALLOW_CREDENTIALS` | 否 | `false` | 是否允许跨域凭证 |
| `PORT` | 否 | `8000` | `scripts/run-prod.sh` 使用的监听端口 |

## 5. Neo4j 要求

数据库必须已经包含业务节点、关系和属性。本服务不创建图谱。

启动时，`Neo4jGraph` 会：

1. 使用 `DB_URL`、`DB_USER`、`DB_PASSWORD` 连接 Neo4j；
2. 验证数据库连通性和账号权限；
3. 自动读取节点属性、关系和方向；
4. 将 Schema 注入 `GraphCypherQAChain` 的生成 Prompt。

如果 Neo4j Schema 在服务运行期间发生变化，请重启服务。

生产环境建议创建专用只读账号。即使应用层已经拦截写 Cypher，也不应给查询服务写权限。

## 6. 启动服务

开发模式：

```bash
uv run uvicorn src.api_server:app --reload
```

或使用生产启动脚本：

```bash
./scripts/run-prod.sh
```

指定端口：

```bash
PORT=8080 ./scripts/run-prod.sh
```

Docker 方式只启动 API，并连接 `.env` 指定的现有 Neo4j：

```bash
docker compose up --build
```

服务器部署推荐使用：

```bash
./scripts/deploy.sh
```

更新代码后再次执行同一命令即可重新构建和启动。查看状态与日志：

```bash
docker compose ps
docker compose logs -f app
```

如果 Neo4j 在宿主机运行，容器内的 `localhost` 指向容器自身。macOS/Windows 通常需要把 `DB_URL` 设置为：

```env
DB_URL=bolt://host.docker.internal:7687
```

## 7. 环境验证

进程健康检查：

```bash
curl -sS http://127.0.0.1:8000/health | python3 -m json.tool
```

预期：

```json
{
  "status": "healthy"
}
```

Neo4j 和 Schema 就绪检查：

```bash
curl -sS http://127.0.0.1:8000/ready | python3 -m json.tool
```

查看自动加载的 Schema：

```bash
curl -sS http://127.0.0.1:8000/api/schema | python3 -m json.tool
```

真实查询：

```bash
curl -sS -X POST http://127.0.0.1:8000/api/ask \
  -H "Content-Type: application/json" \
  -d '{"query":"查询恩施市某村滑坡事件的发生时间"}' \
  | python3 -m json.tool
```

## 8. 自动化测试

```bash
uv run python -m unittest discover -s tests -v
```

这些测试验证：

- API 返回 `cypher` 和 `records`；
- 查询问题校验；
- 写操作和过程调用被拒绝；
- `schema_hints.json` 可以加载。

## 9. 常见问题

### `ModuleNotFoundError`

通常是误用了系统 Python 或其他项目虚拟环境。执行：

```bash
cd /Users/zhangqiaoer/RagProjects/text-to-cypher
uv sync
uv run uvicorn src.api_server:app --reload
```

### `/health` 正常，但 `/ready` 返回 503

说明 FastAPI 已启动，但 Neo4j 初始化失败。检查：

- `DB_URL` 和端口；
- Neo4j 是否启动；
- 用户名、密码和数据库名称；
- 查询账号是否具备读取 Schema 的权限。

### `/api/ask` 返回 500

查看 Uvicorn 终端日志，并检查：

- 模型 API Key、Base URL 和模型名称；
- Neo4j 是否可访问；
- LLM 生成的 Cypher 是否符合当前图结构；
- 查询是否超时。

### 返回 `records: []`

链路可能已经正常执行，只是 Cypher 没有匹配数据。查看响应中的 `cypher`，在 Neo4j Browser 中手工执行，并完善 `schema_hints.json` 中的地名层级和业务术语说明。

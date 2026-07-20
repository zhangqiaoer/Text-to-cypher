# text-to-cypher

面向地质灾害知识图谱的自然语言查询服务。用户提交中文问题，服务根据 Neo4j 实时 Schema 生成只读 Cypher，执行查询并返回生成语句和原始记录。

```text
自然语言问题
  → GraphCypherQAChain
  → LLM 生成 Cypher
  → ReadOnlyNeo4jGraph 安全校验
  → Neo4j 执行查询
  → cypher + records
```

当前项目只负责查询，不负责构建、导入或修改知识图谱。

## 核心实现

- `GraphCypherQAChain`：结合用户问题和数据库 Schema 生成 Cypher。
- `Neo4jGraph`：连接 Neo4j，并在服务初始化时自动读取 Schema。
- `ReadOnlyNeo4jGraph`：执行前拒绝写操作和 `CALL` 过程调用。
- `schema_hints.json`：可选的地灾领域术语和关系解释。
- FastAPI：提供查询、Schema 和健康检查接口。

主要文件：

```text
src/api_server.py                    HTTP API
src/graph_cypher_service.py          Cypher 生成、校验和执行
src/utils.py                         环境变量与项目路径工具
data/input/schema_hints.json         可选业务提示
tests/test_graph_cypher_endpoint.py  自动化测试
```

## 快速开始

环境要求和全部配置说明见 [ENVIRONMENT.md](ENVIRONMENT.md)。

```bash
cd /Users/zhangqiaoer/RagProjects/text-to-cypher
cp .env.example .env
uv sync
uv run uvicorn src.api_server:app --reload
```

也可以使用后端启动脚本：

```bash
./scripts/run-dev.sh
```

服务默认地址：

```text
http://127.0.0.1:8000
```

Swagger 文档：

```text
http://127.0.0.1:8000/docs
```

## 手动查询

```bash
curl -sS -X POST http://127.0.0.1:8000/api/ask \
  -H "Content-Type: application/json" \
  -d '{
    "query": "查询恩施市某村滑坡事件的发生时间",
    "session_id": "manual-test"
  }' | python3 -m json.tool
```

示例响应：

```json
{
  "question": "查询恩施市某村滑坡事件的发生时间",
  "cypher": "MATCH ... RETURN e.name, t.name LIMIT 10",
  "records": [
    {
      "e.name": "恩施市某村滑坡事件",
      "t.name": "2025-07-15 08:30"
    }
  ]
}
```

`records` 的字段由生成 Cypher 的 `RETURN` 子句决定。目前返回 Neo4j 原始查询记录，尚未统一转换为三元组。

## API

### `POST /api/ask`

请求：

```json
{
  "query": "查询恩施市某村滑坡事件的发生时间",
  "session_id": "optional-client-id"
}
```

- `query`：必填，用户自然语言问题。
- `session_id`：可选，仅为客户端兼容保留；当前服务是无状态查询。

响应字段：

- `question`：原始问题。
- `cypher`：LLM 生成并实际执行的 Cypher。
- `records`：Neo4j 返回的查询记录。

### 运维接口

- `GET /health`：检查 API 进程是否运行。
- `GET /ready`：检查 Neo4j 连接和自动 Schema 是否就绪。
- `GET /api/schema`：返回 `Neo4jGraph` 当前加载的结构化 Schema。
- `GET /docs`：FastAPI Swagger 页面。

## Schema 与业务提示

本服务不维护本地 Schema JSON。`Neo4jGraph(refresh_schema=True)` 在首次创建服务对象时从目标 Neo4j 自动读取 Schema，随后在进程内缓存。图结构发生变化后，应重启服务以重新加载。

`data/input/schema_hints.json` 不是 Schema，而是可选的业务语义补充。它适合说明：

- 地灾领域术语与图关系的映射；
- 市、县、乡、镇、村属于地点实体；
- “发生时间”“监测时间”等概念对应的关系；
- 容易混淆的节点或关系含义。

## 安全边界

- Neo4j 必须优先使用只读账号；代码校验不能替代数据库权限。
- 服务拒绝 `CREATE`、`MERGE`、`DELETE`、`SET`、`REMOVE`、`DROP` 等写操作。
- 服务拒绝 LLM 生成的 `CALL` 过程调用。
- 查询有超时和最大结果数量限制。
- 服务只接受自然语言问题，不提供任意 Cypher 执行接口。

## 测试

运行自动化测试：

```bash
uv run python -m unittest discover -s tests -v
```

自动化测试使用模拟服务，不消耗模型额度，也不依赖真实 Neo4j。真实联调使用上面的 `/api/ask` 命令。

## Docker（可选）

`docker-compose.yml` 只启动当前 API，不创建新的 Neo4j。容器通过 `.env` 连接现有数据库：

```bash
docker compose up --build
```

服务器一键部署（首次部署前仍需准备 `.env`）：

```bash
chmod +x scripts/deploy.sh
./scripts/deploy.sh
```

脚本会检查 Docker、Compose 和必要环境变量，构建镜像、启动容器，并等待 `/ready` 通过。

如果 Neo4j 运行在宿主机，容器中的 `DB_URL` 不能使用 `localhost`，macOS/Windows 通常应配置为 `bolt://host.docker.internal:7687`。

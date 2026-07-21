# Text-to-Cypher 错误兜底机制

## 1. 目的

本文说明 `/api/ask` 在线查询链路中的异常处理、降级、重试和日志行为。核心原则是：检索故障不阻塞查询，模型故障可切换备用模型，数据库语法错误只纠正一次，任何 Cypher 在执行前都必须通过只读校验。

## 2. 正常处理链路

```text
用户问题
  -> Question-Cypher 相似样例检索
  -> 实体词典检索
  -> 主模型生成 Cypher
  -> 只读安全校验
  -> Neo4j 执行
  -> 返回 cypher + records
```

每次请求生成唯一 `request_id`，用于关联接口响应、应用日志和 Cypher CSV 日志。

## 3. 分层兜底策略

### 3.1 请求参数校验

- `query` 为空或只有空白字符：FastAPI/Pydantic 返回 HTTP 422。
- `query` 超过 `MAX_QUERY_LENGTH`：返回 HTTP 422。
- 请求体字段必须使用 `query`，传 `question` 会因缺少必填字段而返回 HTTP 422。

参数校验失败不会调用 Embedding、LLM 或 Neo4j。

### 3.2 Embedding 与向量检索失败

Question-Cypher 样例检索和实体词典检索相互独立：

- 样例检索失败：记录 warning，使用空样例继续生成。
- 实体检索失败：记录 warning，使用空实体候选继续生成。
- 两者都失败：仍然使用业务 Schema、schema hints 和用户问题调用 LLM。

因此 Embedding 服务或 ChromaDB 临时异常不会直接导致整个请求失败，但缺少检索上下文可能降低 Cypher 准确率。

### 3.3 主模型失败与备用模型切换

主模型发生连接超时、接口错误、响应解析异常或未进入 Neo4j 查询阶段的其他异常时：

1. 记录主模型错误。
2. 若已配置备用模型，则使用相同问题、检索样例和实体候选重新执行完整生成链路。
3. 响应中 `fallback_used=true`，`model` 和 `thinking_mode` 表示实际成功使用的模型。
4. 未配置备用模型或备用模型也失败时，进入最终失败处理。

注意：数据库执行错误不会通过切换备用模型反复尝试，而是进入专门的 Cypher 纠错流程。

### 3.4 Cypher 只读安全校验

每次 Cypher 执行前都会调用 `validate_read_only_cypher()`：

- 空 Cypher：拒绝执行。
- 包含 `CREATE`、`MERGE`、`DELETE`、`DETACH`、`SET`、`REMOVE`、`DROP`、`LOAD CSV`、`FOREACH`、`GRANT`、`DENY`、`REVOKE`：拒绝执行。
- 包含 `CALL`：拒绝执行。

数据库还应使用只读 Neo4j 账号。代码校验与数据库权限属于两层独立保护，不能互相替代。

### 3.5 Neo4j 查询失败后的单次纠错

如果 Cypher 已进入 `ReadOnlyNeo4jGraph.query()`，并且 Neo4j 返回明确错误：

1. 保存第一次生成的 Cypher 和 Neo4j 原始错误。
2. 将用户问题、失败 Cypher、错误信息、中文业务 Schema、schema hints、相似样例和实体候选组成纠错 Prompt。
3. 使用当前模型生成一条新 Cypher。
4. 新 Cypher 必须与失败 Cypher 不同，并再次通过只读校验。
5. 只执行一次纠正后的 Cypher。

纠错成功时，响应包含：

- `retry_used=true`
- `initial_cypher`：第一次失败的 Cypher
- `initial_query_error`：Neo4j 第一次返回的错误
- `cypher`：纠正后成功执行的 Cypher
- `records`：最终查询结果

如果纠错模型没有生成新语句、纠正后的 Cypher 仍不安全或第二次执行仍失败，请求直接失败，不进行第三次尝试，也不再切换模型。这样可以避免重复请求和不可控的重试循环。

### 3.6 最终失败处理

所有兜底仍无法完成查询时：

- 应用日志记录完整异常堆栈和 `request_id`。
- Cypher CSV 日志记录失败状态、已知 Cypher、模型、错误信息和耗时。
- `/api/ask` 返回 HTTP 500：

```json
{
  "detail": "Failed to process query. request_id=<请求编号>"
}
```

接口不直接向调用方暴露内部异常细节；排查时使用 `request_id` 查询服务器日志。

## 4. 运维接口的错误行为

- `GET /health`：只表示 Web 进程可响应，不检查外部依赖。
- `GET /ready`：初始化服务或读取 Schema 失败时返回 HTTP 503。
- `GET /api/schema`：Neo4j Schema 获取失败时返回 HTTP 500。

部署和接入 Dify 前应以 `/ready` 为准，而不是只检查 `/health`。

## 5. 日志兜底

Cypher CSV 日志写入失败时只记录应用错误，不会反向让一次本来成功的查询失败。CSV 默认记录：

- 时间
- `request_id`
- 用户问题
- 最终 Cypher
- 实际模型
- 成功/失败状态
- 错误信息
- 总耗时

日志按日期和最大行数滚动。

## 6. 当前机制不包含的能力

- 不会对空查询结果自动改写问题或重试。空 `records` 是一次成功查询。
- 不会在 Embedding 检索失败后重试 Embedding 服务。
- 不会对 Neo4j 错误进行无限重试。
- 不会对网络错误使用指数退避。
- 不会自动判断查询结果在业务语义上是否正确。
- 不会将内部错误详情返回给 Dify；详情仅在服务端日志中保留。

## 7. 关键代码位置

- API 参数和 HTTP 错误：`src/api_server.py`
- 主流程、模型切换和 Cypher 纠错：`src/graph_cypher_service.py`
- ChromaDB/Embedding 降级：`src/embedding_retriever.py`
- Cypher CSV 日志：`src/cypher_logger.py`
- 模型、重试相关 Prompt 和限制配置：`src/config.py`

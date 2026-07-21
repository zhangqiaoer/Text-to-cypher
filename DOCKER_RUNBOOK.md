# Docker 部署与测试手册

服务器只需要 Docker 和 Docker Compose v2，不需要在宿主机安装 Python、uv 或项目依赖。以下命令均在项目目录执行：

```bash
cd /home/zhangyuan/mywork/projects/text-to-cypher
```

## 1. 配置固定主模型

正式接口不接受模型选择参数，只读取 `.env` 中的一套主模型配置。

### SQL-QwenCoder

```env
OPENAI_API_NAME=SQL-QwenCoder
OPENAI_API_KEY=sk-xxx
OPENAI_API_BASE=http://172.16.41.254:30075/v1
OPENAI_THINKING_MODE=omit
```

### qwen3.5-27b

```env
OPENAI_API_NAME=qwen3.5-27b
OPENAI_API_KEY=sk-xxx
OPENAI_API_BASE=http://172.16.41.254:30119/v1
OPENAI_THINKING_MODE=omit
```

### Qwen3-32B（关闭思考）

```env
OPENAI_API_NAME=Qwen3-32B
OPENAI_API_KEY=sk-xxx
OPENAI_API_BASE=http://172.16.41.254:30123/v1
OPENAI_THINKING_MODE=disabled
```

### Qwen3-32B（开启思考）

```env
OPENAI_API_NAME=Qwen3-32B
OPENAI_API_KEY=sk-xxx
OPENAI_API_BASE=http://172.16.41.254:30123/v1
OPENAI_THINKING_MODE=enabled
```

`omit` 表示不发送 thinking 参数；`disabled/enabled` 会发送 `chat_template_kwargs.enable_thinking=false/true`。

备用模型使用 `BACKUP_OPENAI_*` 配置。主模型失败时自动调用备用模型，正常情况下不会使用。

## 2. 构建和启动

首次部署或代码发生变化：

```bash
docker compose up -d --build --wait
```

只修改 `.env`、切换固定模型：

```bash
docker compose up -d --force-recreate --wait
```

查看状态：

```bash
docker compose ps
```

服务器地址为 `172.16.40.32` 时，Compose 默认把 API 发布到所有网卡的
`8000` 端口，其他机器通过以下地址调用：

```text
http://172.16.40.32:8000
```

`restart: unless-stopped` 会在进程异常退出或 Docker 服务/机器重启后自动恢复容器；
如果管理员手动执行 `docker compose stop`，则保持停止状态。

## 2.1 独立同步样例到 ChromaDB

样例文件为 `data/input/cypher_examples.jsonl`，每行一个 JSON 对象：

```json
{"question":"用户问题","cypher":"MATCH ... RETURN ... LIMIT 100"}
```

构建镜像后执行同步。`--sync` 会同时删除数据库中已从文件移除的样例：

```bash
docker compose run --rm --no-deps app \
  python scripts/seed_chromadb.py --target all --sync
```

该命令会同步两个独立集合：Question–Cypher 样例集合，以及
`entity_dict.jsonl` 的实体词典集合。只更新实体词典时可执行：

```bash
docker compose run --rm --no-deps app \
  python scripts/seed_chromadb.py --target entities --sync
```

确认输出的 `collection` 数量正确后，在 `.env` 中使用：

```env
CHROMADB_SEED_ON_START=false
```

随后启动或重建 API。以后仅在样例发生新增、修改、删除时重新执行同步命令。

## 3. 健康检查

```bash
curl -sS http://127.0.0.1:8000/health
curl -sS http://127.0.0.1:8000/ready | python3 -m json.tool
```

`/ready` 会显示固定主模型、备用模型、thinking 模式、`retriever_backend=chroma` 和样例数量。

## 4. Docker 内单元测试

镜像构建后执行：

```bash
docker compose run --rm --no-deps -e RETRIEVER_BACKEND=memory app \
  python -m unittest discover -s tests -v
```

单元测试不请求真实 LLM，也不写 Neo4j。

## 5. 模型与 Embedding 接口测试

自动测试候选模型、Qwen3-32B 两种 thinking 模式以及备用模型：

```bash
./scripts/test-models.sh
```

测试 Embedding 维度：

```bash
curl -sS -X POST http://172.16.41.60:9081/v1/embeddings \
  -H 'Authorization: Bearer empty' \
  -H 'Content-Type: application/json' \
  -d '{"model":"bge-m3","input":["恩施市滑坡"]}' \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(len(d["data"][0]["embedding"]))'
```

预期输出 `1024`。

## 6. 真实查询测试

```bash
curl -sS -X POST http://127.0.0.1:8000/api/ask \
  -H 'Content-Type: application/json' \
  -d '{"query":"查询恩施市某村滑坡事件的发生时间"}' \
  | python3 -m json.tool
```

重点检查响应中的：

- `model`：实际使用的主模型或备用模型；
- `fallback_used`：是否发生故障切换；
- `retrieved_examples`：Embedding 检索到的样例和分数；
- `cypher`：生成并执行的查询；
- `records`：Neo4j 查询结果；
- `duration_ms`：总耗时。

## 7. 日志

服务控制台日志：

```bash
docker compose logs -f app
```

应用滚动日志：

```bash
tail -f log/text_to_cypher.log
```

Cypher CSV 记录：

```bash
tail -f log/cypher_generation/$(date +%F).csv
```

ChromaDB 数据持久化在 `./chromadb_data`。启动时会把
`data/input/cypher_examples.json` 中的占位样例幂等写入集合；内存索引只用于测试。

## 8. 停止和重启

```bash
docker compose restart app
docker compose stop
docker compose down
```

`docker compose down` 不会删除现有 Neo4j；该 Compose 只管理 Text-to-Cypher API。

## 9. 回滚

修改前备份位于：

```text
/home/zhangyuan/mywork/projects/text-to-cypher.backup-20260717-115050
```

需要回滚时先停止当前服务，再恢复备份并重新构建。

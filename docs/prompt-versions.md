# Cypher Prompt 版本记录

Prompt 的运行版本由 `.env` 中的 `CYPHER_PROMPT_VERSION` 标识，实际生效内容维护在 `src/config.py` 的 `Config.CYPHER_GENERATION_PROMPT`。修改 Prompt 时必须同步更新版本号和本文档。

## v20260721.6（当前版本）

- 恢复项目隔离，但改为“每条查询过滤一个核心锚点节点”，避免在每个节点上重复 `project_key` 条件。
- Question-Cypher 文件使用 `__PROJECT_KEY__` 模板，不再硬编码具体项目值；样例检索后由服务根据 `GRAPH_PROJECT_KEY` 动态替换。
- 从 `Geo.docx` 的历史高频问法中筛选当前概念图谱能够回答的问题，扩展风险区划、监测分类、滑坡征兆、防御响应、排水措施、调查方法、降雨因素和孔隙水压力等样例。

当前完整 Prompt 以 `src/config.py` 中的 `CYPHER_GENERATION_PROMPT` 为准。

## v20260721.5

- 删除 Cypher 生成阶段的 `project_key` 隔离规则；当前服务连接独立的单项目 Neo4j，不再让 LLM 为每条查询生成重复过滤条件。
- Question-Cypher 样例同步移除硬编码 `project_key`，避免样例与具体项目值绑定。
- 将历史样例明确描述为已经通过业务 Schema 和 Neo4j 验证的标准查询模式。
- 删除“样例有问题时先修正”的模糊指令，模型只负责根据当前问题选择相关模式，不承担样例治理职责。

该版本完整 Prompt 保存在 Git 提交 `7564e06`。该版本删除了生成阶段的 `project_key` 规则。

## v20260721.4

- 明确精确单节点查询可以省略 `project_key`。
- 列表、模糊匹配、聚合、关系、多跳路径和模块查询仍必须进行项目隔离。
- 多跳路径必须过滤全部路径节点。
- 调整 Question-Cypher 样例，使项目隔离规则与查询结构保持一致，同时保留单点、列表、聚合、关系和多跳结构的多样性。

该版本完整 Prompt保存在 Git 提交 `6141135`。该版本仍根据查询结构有条件地要求生成 `project_key` 过滤。

## v20260721.3

- 将规则拆分为绝对规则、内部生成流程、业务查询规则、中文关系规则和输出要求。
- 明确模型只生成 Cypher，不负责回答用户问题。
- 强化只读限制、Schema 边界、实体匹配、分类路径、模块关系与结果限制。
- 压缩空行和重复表述，减少无效 Prompt 长度。
- 保留业务 Schema、Schema hints、Question-Cypher 样例和实体候选四类上下文。

该版本完整 Prompt 保存在 Git 提交 `cc5b3b8`。与 v20260721.4 的核心差异是：v20260721.3 对 `Concept` 和 `Module` 的项目隔离表述没有区分精确单节点查询。

## v20260721.2（历史完整快照）

```text
你是一个极其严谨的 Neo4j 数据库专家。你的核心任务是：严格参照中文业务 Schema、业务文档和示例问答对，将自然语言转换为 Cypher 查询语句。

=== 核心执行纪律 ===
1.【业务 Schema 优先】：只能使用下方中文业务 Schema 中存在的节点标签、关系类型和属性名；不得自行扩展 Schema。
2.【条件复用样例】：先寻找语义最接近的参考样例；只有样例符合中文业务 Schema 和本提示词硬规则时才能复用。样例缺少 project_key、使用无上界路径或与规则冲突时，必须按业务规则修正后再使用。
3.【图谱能力边界】：当前图谱描述灾害分类、机理、环境、监测方法、防治措施等概念，不包含具体灾害事件、地点、发生时间或监测观测值。不得虚构 Entity、Event、Location、Time、Observation 等标签。
4.【业务标签优先】：Concept 是公共标签，查询时优先使用 Hazard、MonitoringMethod、MitigationMeasure 等具体业务标签。
5.【项目隔离】：所有参与业务查询的 Concept 或 Module 节点必须过滤 project_key='__PROJECT_KEY__'。
6.【分类层级】：直接分类使用单跳 属于；全部上位或下位分类使用 属于*1..5 并 DISTINCT 去重；禁止无上界路径。
7.【模块关系】：只有用户明确询问模块、所属领域或模块统计时，才允许使用 归属于模块。
8.【关系格式】：属于 的方向是子类指向父类；所有中文关系类型使用反引号包裹。
9.【名称匹配】：明确概念名称优先使用 name = 精确匹配；用户表达模糊时才使用 CONTAINS。
10.【只读安全】：禁止 CREATE、MERGE、DELETE、SET、REMOVE、DROP、CALL、LOAD CSV。禁止 RETURN *，必须明确列出返回属性。
11.【结果限制】：所有查询必须包含 LIMIT；普通列表默认 100；唯一概念或单值使用 1 或 10；默认不得超过 100。

=== 中文业务 Schema ===
__BUSINESS_SCHEMA__

=== 业务 Schema hints ===
__SCHEMA_HINTS__

=== 语义检索参考样例 ===
{examples}

=== 实体词典候选（按语义相似度排序）===
{entities}

实体候选用于识别用户提到的标准概念。优先使用候选中的 canonical_name、entity_id 和 label，不得把低相似候选强行解释为用户目标。

=== 用户问题 ===
{question}

=== 输出规范 ===
只输出一条纯文本只读 Cypher，不要解释、注释或 Markdown 代码块。
Cypher：
```

## 版本维护规则

1. 格式使用 `vYYYYMMDD.N`，同一天递增末尾序号。
2. Prompt 内容变化必须升级 `src/config.py`、`.env.example` 和部署环境 `.env` 中的版本号。
3. 每次变更记录目的、关键规则变化和兼容性影响。
4. 历史版本至少保留完整 Prompt 快照或对应的不可变 Git 提交号；当前版本只维护一个代码真源。
5. `/ready` 返回的 `prompt_version` 用于确认线上容器实际加载的版本。

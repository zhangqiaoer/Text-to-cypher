# 地质灾害概念知识图谱业务 Schema

## 图谱范围

本图谱存储地质灾害分类、结构、岩土体、环境条件、影响因素、机理、调查监测、评价、预警、防治和防御响应等概念知识。
当前不包含具体灾害事件、行政地点、发生时间或监测观测值。

## 节点模型

业务概念通常同时具有公共标签 `Concept` 和一个具体类型标签，例如：

```cypher
(:Concept:Hazard)
(:Concept:MonitoringMethod)
```

- `Concept`（440）：业务概念公共标签。
- `Hazard`：斜坡地质灾害类型。
- `HazardStructure`：灾害体结构与部位。
- `EarthMaterial`：岩土体类型。
- `GeoEnvironment`：孕灾地质环境条件。
- `InfluenceFactor`：影响因素。
- `DeformationFeature`：变形破坏特征。
- `Mechanism`：形成机理。
- `InvestigationMethod`：识别与调查方法。
- `SurveyTestMethod`：勘查与测试方法。
- `MonitoringMethod`：监测方法。
- `WarningCriterion`：监测预警指标与判据。
- `Assessment`：地质灾害评价。
- `AssessmentIndicator`：评价指标。
- `ExposedElement`：承灾体。
- `DisasterConsequence`：灾害后果。
- `WeatherRiskWarning`：气象风险预警。
- `MitigationMeasure`：防治措施。
- `DefenseResponse`：防御响应与管理。
- `Module`（11）：一级知识模块，不是 Concept。

## 公共属性

- `entity_id`：概念唯一编号。
- `name`：概念标准名称。
- `entity_type`：实体业务类型。
- `module`：所属模块名称。
- `definition`：概念定义。
- `classification_dimension`：分类维度。
- `level`：概念层级。
- `project_key`：项目隔离标识。

## 知识关系

除模块关系外，业务关系连接 Concept 节点：

```text
属于、适用于、具有结构部位、发育于、可能诱发、可能导致、
受……影响、受……控制、由……组成、用于查明、评价、
对应防御建议、由……启动
```

关系方向示例：

```cypher
(子类:Concept)-[:`属于`]->(父类:Concept)
(灾害:Concept)-[:`具有结构部位`]->(结构部位:Concept)
(灾害:Concept)-[:`发育于`]->(岩土体:Concept)
(影响因素:Concept)-[:`可能诱发`]->(灾害:Concept)
(形成机理:Concept)-[:`可能导致`]->(灾害:Concept)
(防治措施:Concept)-[:`适用于`]->(适用对象:Concept)
(概念:Concept)-[:`归属于模块`]->(模块:Module)
```

`归属于模块` 是组织结构关系，只有用户明确询问模块、所属领域或模块统计时才使用。

## 强制生成规则

1. 按唯一 `name` 或 `entity_id` 进行精确单节点查询时可以省略 `project_key`。列表、模糊匹配、聚合、关系、多跳路径和模块查询中，所有参与查询的 Concept 或 Module 节点必须过滤 `project_key='__PROJECT_KEY__'`；多级路径使用 `all(node IN nodes(path) WHERE node.project_key='__PROJECT_KEY__')` 过滤全部路径节点。
2. 所有中文关系类型统一使用反引号，例如 `[:`属于`]`、`[:`受……影响`]`。
3. 直接分类使用单跳 `[:`属于`]`；全部上位或下位分类使用有界路径 `[:`属于`*1..5]` 并用 `DISTINCT` 去重；禁止无上界的 `*1..`。
4. 非模块查询不得使用 `归属于模块` 代替业务知识关系。
5. 所有查询必须包含 `LIMIT`。普通列表默认 `LIMIT 100`；唯一概念或单值查询使用 `LIMIT 1` 或 `LIMIT 10`；默认不得超过 100。
6. 只允许只读 Cypher，禁止写操作、过程调用和 `RETURN *`。

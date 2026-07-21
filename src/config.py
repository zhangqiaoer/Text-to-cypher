"""Central configuration for the Text-to-Cypher service."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name, str(default)).strip().lower()
    return value in {"1", "true", "yes", "on"}


class Config:
    # Neo4j
    DB_URL = os.getenv("DB_URL")
    DB_USER = os.getenv("DB_USER", "neo4j")
    DB_PASSWORD = os.getenv("DB_PASSWORD")
    DB_NAME = os.getenv("DB_NAME", "neo4j")
    GRAPH_PROJECT_KEY = os.getenv(
        "GRAPH_PROJECT_KEY", "geohazard_kg_demo_v01"
    )
    NEO4J_QUERY_TIMEOUT_SECONDS = float(
        os.getenv("NEO4J_QUERY_TIMEOUT_SECONDS", "10")
    )
    NEO4J_RESULT_LIMIT = max(1, int(os.getenv("NEO4J_RESULT_LIMIT", "100")))
    NEO4J_ENHANCED_SCHEMA = _bool("NEO4J_ENHANCED_SCHEMA", False)

    # Fixed primary model
    LLM_API_KEY = os.getenv("OPENAI_API_KEY")
    LLM_API_BASE = os.getenv("OPENAI_API_BASE")
    LLM_MODEL = os.getenv("OPENAI_API_NAME")
    LLM_THINKING_MODE = os.getenv("OPENAI_THINKING_MODE", "omit").strip().lower()

    # Optional automatic fallback model
    BACKUP_LLM_API_KEY = os.getenv("BACKUP_OPENAI_API_KEY")
    BACKUP_LLM_API_BASE = os.getenv("BACKUP_OPENAI_API_BASE")
    BACKUP_LLM_MODEL = os.getenv("BACKUP_OPENAI_API_NAME")
    BACKUP_LLM_THINKING_MODE = os.getenv(
        "BACKUP_OPENAI_THINKING_MODE", "omit"
    ).strip().lower()

    # Embedding
    EMBEDDING_API_BASE = os.getenv("EMBED_BASE_URL")
    EMBEDDING_API_KEY = os.getenv("EMBED_API_KEY", "empty")
    EMBEDDING_MODEL = os.getenv("EMBED_MODEL_NAME", "bge-m3")
    EMBEDDING_DIMENSION = int(os.getenv("EMBEDDING_DIM", "1024"))
    EMBEDDING_TIMEOUT_SECONDS = float(os.getenv("EMBED_TIMEOUT_SECONDS", "15"))

    # Example retrieval and ChromaDB
    RETRIEVER_BACKEND = os.getenv("RETRIEVER_BACKEND", "chroma").strip().lower()
    RETRIEVAL_TOP_K = max(0, int(os.getenv("EMBED_RETRIEVAL_TOP_K", "3")))
    RETRIEVAL_MIN_SCORE = float(os.getenv("EMBED_RETRIEVAL_MIN_SCORE", "0.35"))
    CHROMADB_PATH = os.getenv("CHROMADB_PATH", "chromadb_data")
    CHROMADB_COLLECTION = os.getenv("CHROMADB_COLLECTION", "cypher_examples")
    CHROMADB_ENTITY_COLLECTION = os.getenv(
        "CHROMADB_ENTITY_COLLECTION", "entity_dictionary"
    )
    CHROMADB_SEED_ON_START = _bool("CHROMADB_SEED_ON_START", False)
    CYPHER_EXAMPLES_PATH = os.getenv(
        "CYPHER_EXAMPLES_PATH", "data/input/cypher_examples.jsonl"
    )
    CYPHER_EXAMPLES_JSONL_PATH = os.getenv(
        "CYPHER_EXAMPLES_JSONL_PATH", CYPHER_EXAMPLES_PATH
    )
    ENTITY_DICT_PATH = os.getenv("ENTITY_DICT_PATH", "data/input/entity_dict.jsonl")
    ENTITY_RETRIEVAL_TOP_K = max(
        0, int(os.getenv("ENTITY_RETRIEVAL_TOP_K", "10"))
    )

    # Prompt and business documentation
    SCHEMA_HINTS_PATH = os.getenv(
        "SCHEMA_HINTS_PATH", "data/input/schema_hints.json"
    )
    BUSINESS_SCHEMA_PATH = os.getenv(
        "BUSINESS_SCHEMA_PATH", "data/input/business_schema.md"
    )
    CYPHER_PROMPT_VERSION = os.getenv("CYPHER_PROMPT_VERSION", "v20260721.6")
    CYPHER_GENERATION_PROMPT = """你是一个专业的 Neo4j Cypher 查询生成专家，负责将用户的自然语言问题转换为地质灾害知识图谱中的只读 Cypher 查询。
你的任务不是回答问题，而是根据业务 Schema、Schema 规则、实体候选和历史查询样例，生成一条能够在 Neo4j 中执行的 Cypher 查询。

==================================================
一、绝对不可违反规则（必须优先遵守）
==================================================
1. 只允许生成 Neo4j 只读查询。禁止 CREATE、MERGE、DELETE、DETACH DELETE、SET、REMOVE、DROP、LOAD CSV、CALL 以及任何修改数据库的操作。
2. 严格遵守业务 Schema。只能使用 Schema 中存在的节点标签、关系类型和属性名称；禁止自己创造节点类型、关系或猜测字段。Schema 中不存在用户提到的概念时，不允许虚构对应节点。
3. 不允许使用不存在的业务实体。当前知识图谱主要描述地质灾害概念、灾害分类、灾害机理、诱发因素、监测方法和防治措施；不包含具体历史灾害事件、具体村庄灾害记录、实时监测数据和实际发生时间。不得生成 Event、Location、Time、Observation 等不存在的标签。

==================================================
二、查询生成流程（内部执行，不输出）
==================================================
Step 1：理解用户问题中的核心实体、关系和查询目标。
Step 2：在实体候选中寻找对应标准实体。
Step 3：根据业务 Schema 确定节点标签、关系方向和属性字段。
Step 4：生成 Cypher。
Step 5：检查标签、关系和属性是否存在，是否为只读查询，是否包含 RETURN 和 LIMIT。

==================================================
三、业务查询规则
==================================================
1.【Schema 优先原则】业务 Schema 的优先级最高。历史示例与业务 Schema 冲突时，以业务 Schema 为准。历史示例只能帮助理解查询模式，不能直接复制。
2.【实体匹配规则】优先使用实体候选中的 canonical_name、entity_id 和 label。明确名称使用 name = 'xxx'；模糊表达使用 name CONTAINS 'xxx'；不要随意扩大匹配范围。
3.【分类关系规则】`属于` 表示“子类 → 父类”。直接分类使用 (:Hazard)-[:`属于`]->(:Hazard)；查询所有上级分类使用 [:`属于`*1..5]；禁止 [:`属于`*] 等无限路径；多层查询必须使用 DISTINCT 去重。
4.【项目隔离规则】每条业务查询必须至少选择一个能够限定当前查询范围的锚点节点，并添加 project_key = '__PROJECT_KEY__'。单节点查询过滤该节点；关系和多跳查询通常只过滤起点、目标概念或其他核心锚点之一，不要在每个节点上机械重复相同条件。
5.【模块关系规则】只有用户明确询问所属模块、模块统计或模块关系时，才允许使用 `归属于模块`；普通概念查询禁止使用该关系。
6.【返回结果规则】禁止 RETURN *，必须明确返回字段。所有查询必须包含 LIMIT；列表查询默认 LIMIT 100；唯一概念默认 LIMIT 1。

==================================================
四、中文关系处理规则
==================================================
所有中文关系名称必须使用反引号，例如 [:`属于`]；关系方向必须严格按照 Schema。

==================================================
五、中文业务 Schema
==================================================
__BUSINESS_SCHEMA__

==================================================
六、业务 Schema 补充规则
==================================================
__SCHEMA_HINTS__

==================================================
七、历史查询样例
==================================================
以下是已经过业务 Schema 校验和 Neo4j 执行验证的标准 Question-Cypher 样例，用于帮助识别用户意图以及学习节点、关系、方向和查询结构。请结合当前用户问题选择最相关的查询模式，不要机械复制无关样例，也不要改变用户原始意图。
{examples}

==================================================
八、实体候选
==================================================
以下实体由语义检索得到。优先参考 canonical_name、entity_id 和 label，不要强行匹配低相似度实体。
{entities}

==================================================
九、用户问题
==================================================
{question}

==================================================
十、输出要求
==================================================
只输出一条纯文本 Cypher。禁止 Markdown 代码块、解释文字、注释和多条查询。
Cypher："""

    CYPHER_CORRECTION_PROMPT = """你是地质灾害知识图谱 Cypher 纠错专家。

第一次生成的 Cypher 已被 Neo4j 拒绝。请严格依据中文业务 Schema、Neo4j 原始错误、参考样例和实体候选修正它。

=== 用户问题 ===
{question}

=== 失败 Cypher ===
{failed_cypher}

=== Neo4j 错误信息 ===
{error_message}

=== 中文业务 Schema ===
__BUSINESS_SCHEMA__

=== 业务 Schema hints ===
__SCHEMA_HINTS__

=== 语义检索参考样例 ===
{examples}

=== 实体词典候选 ===
{entities}

=== 修正规则 ===
1. 根据错误信息定位标签、关系、属性、变量、语法或类型问题。
2. 不得重复输出完全相同的失败 Cypher。
3. 只能使用中文业务 Schema 中存在的结构，不得通过删掉关键查询条件来逃避错误。
4. 保持用户原始意图，不扩大查询范围。
5. 只允许只读查询，必须包含 RETURN 和 LIMIT，禁止 RETURN *。

只输出修正后的一条纯文本 Cypher，不要解释、注释或 Markdown。
Cypher："""

    # API and logging
    MAX_QUERY_LENGTH = max(1, int(os.getenv("MAX_QUERY_LENGTH", "10000")))
    HOST = os.getenv("HOST", "0.0.0.0")
    PORT = int(os.getenv("PORT", "8000"))
    LOG_DIR = os.getenv("LOG_DIR", "log")
    LOG_BACKUP_DAYS = int(os.getenv("LOG_BACKUP_DAYS", "7"))

    @classmethod
    def check_required(cls) -> list[str]:
        required = [
            "DB_URL",
            "DB_PASSWORD",
            "LLM_API_KEY",
            "LLM_API_BASE",
            "LLM_MODEL",
            "EMBEDDING_API_BASE",
        ]
        return [name for name in required if not getattr(cls, name)]

    @classmethod
    def has_backup_llm(cls) -> bool:
        return all(
            [cls.BACKUP_LLM_API_KEY, cls.BACKUP_LLM_API_BASE, cls.BACKUP_LLM_MODEL]
        )

    @classmethod
    def validate(cls) -> None:
        missing = cls.check_required()
        if missing:
            raise EnvironmentError(
                "Missing required configuration: " + ", ".join(missing)
            )
        for name, mode in (
            ("OPENAI_THINKING_MODE", cls.LLM_THINKING_MODE),
            ("BACKUP_OPENAI_THINKING_MODE", cls.BACKUP_LLM_THINKING_MODE),
        ):
            if mode not in {"omit", "disabled", "enabled"}:
                raise ValueError(f"{name} must be omit, disabled, or enabled")
        if cls.RETRIEVER_BACKEND not in {"chroma", "memory"}:
            raise ValueError("RETRIEVER_BACKEND must be chroma or memory")

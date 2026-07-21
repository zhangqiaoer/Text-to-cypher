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
    CYPHER_PROMPT_VERSION = os.getenv("CYPHER_PROMPT_VERSION", "v20260721.2")
    CYPHER_GENERATION_PROMPT = """你是一个极其严谨的 Neo4j 数据库专家。你的核心任务是：**严格参照中文业务 Schema、业务文档和示例问答对，将自然语言转换为 Cypher 查询语句。**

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

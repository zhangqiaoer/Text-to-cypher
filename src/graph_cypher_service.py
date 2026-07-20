"""Natural-language to Cypher execution backed by ``langchain-neo4j``."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Mapping
from datetime import date, datetime, time as datetime_time
from pathlib import Path
from threading import RLock
from typing import Any

from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from langchain_neo4j import Neo4jGraph
from langchain_neo4j.chains.graph_qa.cypher import GraphCypherQAChain
from neo4j.graph import Node, Path as Neo4jPath, Relationship

from src.cypher_logger import CypherGenerationLogger
from src.embedding_retriever import create_example_retriever, format_examples
from src.utils import get_env_variable, get_project_root

logger = logging.getLogger(__name__)


_WRITE_CLAUSE = re.compile(
    r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD\s+CSV|FOREACH|GRANT|DENY|REVOKE)\b",
    re.IGNORECASE,
)
_CALL_CLAUSE = re.compile(r"\bCALL\b", re.IGNORECASE)


def validate_read_only_cypher(query: str) -> None:
    if not query or not query.strip():
        raise ValueError("Generated Cypher query is empty.")
    if _WRITE_CLAUSE.search(query):
        raise ValueError("Generated Cypher contains a write operation.")
    if _CALL_CLAUSE.search(query):
        raise ValueError("Generated Cypher procedure calls are not allowed.")


class ReadOnlyNeo4jGraph(Neo4jGraph):
    def query(
        self,
        query: str,
        params: dict = {},
        session_params: dict = {},
    ) -> list[dict[str, Any]]:
        validate_read_only_cypher(query)
        return super().query(query, params=params, session_params=session_params)


def _json_safe(value: Any) -> Any:
    if isinstance(value, Node):
        return {
            "element_id": value.element_id,
            "labels": sorted(value.labels),
            "properties": dict(value),
        }
    if isinstance(value, Relationship):
        return {
            "element_id": value.element_id,
            "type": value.type,
            "start_node_element_id": value.start_node.element_id,
            "end_node_element_id": value.end_node.element_id,
            "properties": dict(value),
        }
    if isinstance(value, Neo4jPath):
        return {
            "nodes": [_json_safe(node) for node in value.nodes],
            "relationships": [_json_safe(rel) for rel in value.relationships],
        }
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (datetime, date, datetime_time)):
        return value.isoformat()
    return value


def _load_schema_hints() -> dict[str, Any] | None:
    raw_path = os.getenv("SCHEMA_HINTS_PATH", "data/input/schema_hints.json")
    if not raw_path:
        return None
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = get_project_root() / path
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def _generation_prompt() -> ChatPromptTemplate:
    hints = _load_schema_hints()
    hints_text = json.dumps(hints, ensure_ascii=False, indent=2) if hints else "无"
    hints_text = hints_text.replace("{", "{{").replace("}", "}}")
    template = """你是地质灾害概念知识图谱的 Cypher 查询生成器。
当前图谱描述灾害分类、机理、环境、监测方法、防治措施等概念，不包含具体灾害事件、地点、发生时间或监测观测值。
只使用下方 Schema 中存在的节点标签、关系类型和属性名。
只生成只读 Cypher，禁止 CREATE、MERGE、DELETE、SET、REMOVE、DROP、CALL。
Concept 是业务概念的公共标签，查询时优先使用 Hazard、MonitoringMethod 等具体业务标签。
不得虚构 Entity、Event、Location、Time、Observation 等标签，也不得虚构 Schema 中不存在的关系。
查询分类时注意 属于 关系方向为子类指向父类。
中文关系类型统一使用反引号包裹，尤其是包含省略号等标点的关系名。
对于明确的概念名称优先使用 name = 精确匹配；只有用户表达模糊时才使用 CONTAINS。
参考示例只能用于理解查询结构；如果示例与实时 Schema 冲突，以实时 Schema 为准。
查询必须包含 RETURN 和 LIMIT。只输出 Cypher，不要解释或使用 Markdown 代码块。

Schema:
{schema}

Schema hints:
""" + hints_text + """

语义检索到的参考示例:
{examples}

用户问题：{question}
Cypher："""
    return ChatPromptTemplate.from_template(template)


def _required_model_setting(primary: str) -> str:
    value = os.getenv(primary)
    if not value:
        raise EnvironmentError(f"Required environment variable '{primary}' is not set.")
    return value


def _make_llm(prefix: str = "OPENAI") -> tuple[ChatOpenAI, str, str]:
    """Build a model from the fixed primary or optional backup .env config."""
    base_url = _required_model_setting(f"{prefix}_API_BASE")
    model = _required_model_setting(f"{prefix}_API_NAME")
    api_key = _required_model_setting(f"{prefix}_API_KEY")
    thinking_mode = os.getenv(f"{prefix}_THINKING_MODE", "omit").strip().lower()
    if thinking_mode not in {"omit", "disabled", "enabled"}:
        raise ValueError(
            "OPENAI_THINKING_MODE must be omit, disabled, or enabled."
        )
    kwargs: dict[str, Any] = {}
    if thinking_mode != "omit":
        kwargs["extra_body"] = {
            "chat_template_kwargs": {
                "enable_thinking": thinking_mode == "enabled"
            }
        }
    llm = ChatOpenAI(
        base_url=base_url,
        api_key=api_key,
        model=model,
        temperature=0,
        **kwargs,
    )
    return llm, model, thinking_mode


class GraphCypherService:
    def __init__(self) -> None:
        self.graph = ReadOnlyNeo4jGraph(
            url=get_env_variable("DB_URL"),
            username=get_env_variable("DB_USER", default="neo4j"),
            password=get_env_variable("DB_PASSWORD"),
            database=get_env_variable("DB_NAME", default="neo4j"),
            timeout=float(os.getenv("NEO4J_QUERY_TIMEOUT_SECONDS", "10")),
            sanitize=True,
            refresh_schema=True,
            enhanced_schema=False,
        )
        primary_llm, self.model_name, self.thinking_mode = _make_llm()
        self.retriever = create_example_retriever()
        self.cypher_logger = CypherGenerationLogger()
        self.chain = self._build_chain(primary_llm)
        self.backup_chain = None
        self.backup_model_name = None
        self.backup_thinking_mode = None
        if all(
            os.getenv(name)
            for name in (
                "BACKUP_OPENAI_API_NAME",
                "BACKUP_OPENAI_API_KEY",
                "BACKUP_OPENAI_API_BASE",
            )
        ):
            backup_llm, self.backup_model_name, self.backup_thinking_mode = _make_llm(
                "BACKUP_OPENAI"
            )
            self.backup_chain = self._build_chain(backup_llm)

    def _build_chain(self, llm: ChatOpenAI) -> GraphCypherQAChain:
        return GraphCypherQAChain.from_llm(
            llm=llm,
            graph=self.graph,
            cypher_prompt=_generation_prompt(),
            validate_cypher=True,
            top_k=max(1, int(os.getenv("NEO4J_RESULT_LIMIT", "100"))),
            return_direct=True,
            return_intermediate_steps=True,
            allow_dangerous_requests=True,
        )

    def ask(self, question: str, request_id: str) -> dict[str, Any]:
        started = time.perf_counter()
        retrieval_started = time.perf_counter()
        examples = []
        cypher = ""
        model_used = self.model_name
        thinking_mode_used = self.thinking_mode
        fallback_used = False
        primary_error = None
        logger.info("用户问题 [%s]: %s", request_id, question)
        try:
            try:
                examples = self.retriever.retrieve(question)
            except Exception as retrieval_error:
                logger.warning(
                    "Embedding 检索失败 [%s]: %s", request_id, retrieval_error,
                    exc_info=True,
                )
                examples = []
            logger.info(
                "相似问答对 [%s]: %s（耗时 %.2f ms）",
                request_id,
                [item.public_dict() for item in examples],
                (time.perf_counter() - retrieval_started) * 1000,
            )
            chain_input = {"query": question, "examples": format_examples(examples)}
            generation_started = time.perf_counter()
            try:
                result = self.chain.invoke(chain_input)
            except Exception as exc:
                if not self.backup_chain:
                    raise
                primary_error = f"{type(exc).__name__}: {exc}"
                logger.warning(
                    "主模型失败 [%s]，切换备用模型 %s: %s",
                    request_id, self.backup_model_name, primary_error,
                )
                fallback_used = True
                model_used = self.backup_model_name or "backup"
                thinking_mode_used = self.backup_thinking_mode or "omit"
                result = self.backup_chain.invoke(chain_input)
            steps = result.get("intermediate_steps", [])
            cypher = steps[0].get("query", "") if steps else ""
            records = _json_safe(result.get("result", []))
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.info("生成 Cypher [%s]: %s", request_id, cypher)
            logger.info(
                "查询完成 [%s]: model=%s records=%d generation=%.2f ms total=%.2f ms",
                request_id, model_used, len(records),
                (time.perf_counter() - generation_started) * 1000, elapsed_ms,
            )
            self.cypher_logger.log(
                request_id, question, cypher, model_used, True,
                duration_ms=elapsed_ms,
            )
            return {
                "model": model_used,
                "thinking_mode": thinking_mode_used,
                "fallback_used": fallback_used,
                "retrieved_examples": [item.public_dict() for item in examples],
                "cypher": cypher,
                "records": records,
                "duration_ms": elapsed_ms,
            }
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.exception("查询失败 [%s]: %s", request_id, exc)
            self.cypher_logger.log(
                request_id, question, cypher, model_used, False,
                error_message=str(exc), duration_ms=elapsed_ms,
            )
            raise

    def close(self) -> None:
        self.retriever.close()
        self.graph.close()

    def structured_schema(self) -> dict[str, Any]:
        return _json_safe(self.graph.get_structured_schema)

    def schema_summary(self) -> dict[str, Any]:
        schema = self.graph.get_structured_schema
        return {
            "node_properties": len(schema.get("node_props", {})),
            "relationships": len(schema.get("relationships", [])),
            "model": self.model_name,
            "thinking_mode": self.thinking_mode,
            "backup_model": self.backup_model_name,
            "retriever_backend": self.retriever.backend,
            "example_count": self.retriever.count(),
        }


_SERVICE: GraphCypherService | None = None
_SERVICE_LOCK = RLock()


def get_graph_cypher_service() -> GraphCypherService:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = GraphCypherService()
        return _SERVICE


def close_graph_cypher_service() -> None:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is not None:
            _SERVICE.close()
            _SERVICE = None

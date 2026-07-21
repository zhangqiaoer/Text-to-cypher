"""Natural-language to Cypher execution backed by ``langchain-neo4j``."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Mapping
from datetime import date, datetime, time as datetime_time
from pathlib import Path
from threading import RLock, local
from typing import Any

from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from langchain_neo4j import Neo4jGraph
from langchain_neo4j.chains.graph_qa.cypher import GraphCypherQAChain
from neo4j.graph import Node, Path as Neo4jPath, Relationship

from src.cypher_logger import CypherGenerationLogger
from src.config import Config
from src.embedding_retriever import (
    create_entity_retriever,
    create_example_retriever,
    format_entities,
    format_examples,
)
from src.utils import get_project_root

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
    def __init__(self, *args, **kwargs):
        self._execution_state = local()
        super().__init__(*args, **kwargs)

    def reset_execution_state(self) -> None:
        self._execution_state.query = ""
        self._execution_state.error = None

    def execution_failure(self) -> tuple[str, Exception | None]:
        return (
            getattr(self._execution_state, "query", ""),
            getattr(self._execution_state, "error", None),
        )

    def query(
        self,
        query: str,
        params: dict = {},
        session_params: dict = {},
    ) -> list[dict[str, Any]]:
        self._execution_state.query = query
        self._execution_state.error = None
        validate_read_only_cypher(query)
        try:
            return super().query(query, params=params, session_params=session_params)
        except Exception as exc:
            self._execution_state.error = exc
            raise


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
    raw_path = Config.SCHEMA_HINTS_PATH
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
    template = Config.CYPHER_GENERATION_PROMPT.replace(
        "__SCHEMA_HINTS__", hints_text
    ).replace(
        "__BUSINESS_SCHEMA__", _business_schema_text(escape_braces=True)
    ).replace(
        "__PROJECT_KEY__", Config.GRAPH_PROJECT_KEY
    )
    return ChatPromptTemplate.from_template(template)


def _schema_hints_text(escape_braces: bool = False) -> str:
    hints = _load_schema_hints()
    value = json.dumps(hints, ensure_ascii=False, indent=2) if hints else "无"
    return value.replace("{", "{{").replace("}", "}}") if escape_braces else value


def _business_schema_text(escape_braces: bool = False) -> str:
    path = Path(Config.BUSINESS_SCHEMA_PATH).expanduser()
    if not path.is_absolute():
        path = get_project_root() / path
    if not path.exists():
        raise FileNotFoundError(f"Business schema file not found: {path}")
    value = path.read_text(encoding="utf-8").replace(
        "__PROJECT_KEY__", Config.GRAPH_PROJECT_KEY
    )
    return value.replace("{", "{{").replace("}", "}}") if escape_braces else value


def _extract_cypher(content: Any) -> str:
    if isinstance(content, list):
        content = "".join(
            str(item.get("text", "")) if isinstance(item, dict) else str(item)
            for item in content
        )
    value = str(content).strip()
    value = re.sub(r"^```(?:cypher)?\s*", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s*```$", "", value).strip()
    return value


def _make_llm(prefix: str = "OPENAI") -> tuple[ChatOpenAI, str, str]:
    """Build a model from the fixed primary or optional backup .env config."""
    if prefix == "OPENAI":
        base_url, model, api_key, thinking_mode = (
            Config.LLM_API_BASE,
            Config.LLM_MODEL,
            Config.LLM_API_KEY,
            Config.LLM_THINKING_MODE,
        )
    else:
        base_url, model, api_key, thinking_mode = (
            Config.BACKUP_LLM_API_BASE,
            Config.BACKUP_LLM_MODEL,
            Config.BACKUP_LLM_API_KEY,
            Config.BACKUP_LLM_THINKING_MODE,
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
        Config.validate()
        self.graph = ReadOnlyNeo4jGraph(
            url=Config.DB_URL,
            username=Config.DB_USER,
            password=Config.DB_PASSWORD,
            database=Config.DB_NAME,
            timeout=Config.NEO4J_QUERY_TIMEOUT_SECONDS,
            sanitize=True,
            refresh_schema=True,
            enhanced_schema=Config.NEO4J_ENHANCED_SCHEMA,
        )
        self.primary_llm, self.model_name, self.thinking_mode = _make_llm()
        self.retriever = create_example_retriever()
        self.entity_retriever = create_entity_retriever()
        self.cypher_logger = CypherGenerationLogger()
        self.chain = self._build_chain(self.primary_llm)
        self.backup_chain = None
        self.backup_llm = None
        self.backup_model_name = None
        self.backup_thinking_mode = None
        if Config.has_backup_llm():
            self.backup_llm, self.backup_model_name, self.backup_thinking_mode = _make_llm(
                "BACKUP_OPENAI"
            )
            self.backup_chain = self._build_chain(self.backup_llm)

    def _build_chain(self, llm: ChatOpenAI) -> GraphCypherQAChain:
        return GraphCypherQAChain.from_llm(
            llm=llm,
            graph=self.graph,
            cypher_prompt=_generation_prompt(),
            validate_cypher=True,
            top_k=Config.NEO4J_RESULT_LIMIT,
            return_direct=True,
            return_intermediate_steps=True,
            allow_dangerous_requests=True,
        )

    def _correct_and_execute(
        self,
        *,
        llm: ChatOpenAI,
        question: str,
        failed_cypher: str,
        error: Exception,
        examples_text: str,
        entities_text: str,
        request_id: str,
    ) -> tuple[str, list[dict[str, Any]]]:
        logger.warning(
            "首次 Cypher 执行失败 [%s]: cypher=%s error=%s",
            request_id,
            failed_cypher,
            error,
        )
        prompt = Config.CYPHER_CORRECTION_PROMPT.format(
            question=question,
            failed_cypher=failed_cypher,
            error_message=str(error),
            examples=examples_text,
            entities=entities_text,
        ).replace(
            "__SCHEMA_HINTS__", _schema_hints_text()
        ).replace(
            "__BUSINESS_SCHEMA__", _business_schema_text()
        ).replace(
            "__PROJECT_KEY__", Config.GRAPH_PROJECT_KEY
        )
        response = llm.invoke(prompt)
        corrected_cypher = _extract_cypher(response.content)
        if not corrected_cypher or corrected_cypher == failed_cypher.strip():
            raise RuntimeError("纠错模型未生成新的有效 Cypher") from error
        validate_read_only_cypher(corrected_cypher)
        logger.info("二次生成 Cypher [%s]: %s", request_id, corrected_cypher)
        records = self.graph.query(corrected_cypher)
        return corrected_cypher, records

    def _invoke_chain_with_query_retry(
        self,
        *,
        chain: GraphCypherQAChain,
        llm: ChatOpenAI,
        chain_input: dict[str, str],
        question: str,
        examples_text: str,
        entities_text: str,
        request_id: str,
    ) -> tuple[str, list[dict[str, Any]], bool, str | None, str | None]:
        self.graph.reset_execution_state()
        try:
            result = chain.invoke(chain_input)
            steps = result.get("intermediate_steps", [])
            cypher = steps[0].get("query", "") if steps else ""
            return cypher, result.get("result", []), False, None, None
        except Exception:
            failed_cypher, query_error = self.graph.execution_failure()
            if not failed_cypher or query_error is None:
                raise
            corrected_cypher, records = self._correct_and_execute(
                llm=llm,
                question=question,
                failed_cypher=failed_cypher,
                error=query_error,
                examples_text=examples_text,
                entities_text=entities_text,
                request_id=request_id,
            )
            return corrected_cypher, records, True, failed_cypher, str(query_error)

    def ask(self, question: str, request_id: str) -> dict[str, Any]:
        started = time.perf_counter()
        retrieval_started = time.perf_counter()
        examples = []
        entities = []
        cypher = ""
        model_used = self.model_name
        thinking_mode_used = self.thinking_mode
        fallback_used = False
        primary_error = None
        retry_used = False
        initial_cypher = None
        initial_query_error = None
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
            try:
                entities = self.entity_retriever.retrieve(question)
            except Exception as retrieval_error:
                logger.warning(
                    "实体词典检索失败 [%s]: %s",
                    request_id,
                    retrieval_error,
                    exc_info=True,
                )
                entities = []
            logger.info(
                "相似问答对 [%s]: %s（耗时 %.2f ms）",
                request_id,
                [item.public_dict() for item in examples],
                (time.perf_counter() - retrieval_started) * 1000,
            )
            logger.info(
                "实体候选 [%s]: %s", request_id,
                [item.public_dict() for item in entities],
            )
            examples_text = format_examples(examples)
            entities_text = format_entities(entities)
            chain_input = {
                "query": question,
                "examples": examples_text,
                "entities": entities_text,
            }
            generation_started = time.perf_counter()
            try:
                cypher, raw_records, retry_used, initial_cypher, initial_query_error = (
                    self._invoke_chain_with_query_retry(
                        chain=self.chain,
                        llm=self.primary_llm,
                        chain_input=chain_input,
                        question=question,
                        examples_text=examples_text,
                        entities_text=entities_text,
                        request_id=request_id,
                    )
                )
            except Exception as exc:
                failed_query, failed_query_error = self.graph.execution_failure()
                if failed_query and failed_query_error is not None:
                    # A database error has already consumed its single correction attempt.
                    raise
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
                cypher, raw_records, retry_used, initial_cypher, initial_query_error = (
                    self._invoke_chain_with_query_retry(
                        chain=self.backup_chain,
                        llm=self.backup_llm,
                        chain_input=chain_input,
                        question=question,
                        examples_text=examples_text,
                        entities_text=entities_text,
                        request_id=request_id,
                    )
                )
            records = _json_safe(raw_records)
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
                "retrieved_entities": [item.public_dict() for item in entities],
                "retry_used": retry_used,
                "initial_cypher": initial_cypher,
                "initial_query_error": initial_query_error,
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
        self.entity_retriever.close()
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
            "prompt_version": Config.CYPHER_PROMPT_VERSION,
            "schema_source": "business_schema+neo4j_validation",
            "project_key": Config.GRAPH_PROJECT_KEY,
            "retriever_backend": self.retriever.backend,
            "example_count": self.retriever.count(),
            "entity_count": self.entity_retriever.count(),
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

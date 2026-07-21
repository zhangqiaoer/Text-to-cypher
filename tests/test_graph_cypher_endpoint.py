import unittest
import json
from types import SimpleNamespace
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import src.api_server as api_server
from src.config import Config
from src.embedding_retriever import (
    RetrievedEntity,
    RetrievedExample,
    _cosine_similarity,
    format_entities,
    format_examples,
)
from src.graph_cypher_service import (
    GraphCypherService,
    _extract_cypher,
    validate_read_only_cypher,
)


class FakeGraphCypherService:
    def ask(self, question: str, request_id: str):
        return {
            "model": "test-model",
            "thinking_mode": "omit",
            "retrieved_examples": [],
            "cypher": "MATCH (n) RETURN n LIMIT 10",
            "records": [{"n": {"name": "测试"}}],
            "duration_ms": 1.0,
        }


class GraphCypherEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_ask_returns_cypher_records_and_request_id(self):
        request = api_server.QueryRequest(query="查询滑坡", session_id="test")
        with patch(
            "src.api_server.get_graph_cypher_service",
            return_value=FakeGraphCypherService(),
        ):
            response = await api_server.ask(request)

        self.assertTrue(response["request_id"])
        self.assertIn("MATCH", response["cypher"])
        self.assertEqual(response["model"], "test-model")
        self.assertEqual(response["records"][0]["n"]["name"], "测试")

    def test_read_only_validation(self):
        validate_read_only_cypher("MATCH (n) RETURN n LIMIT 10")
        for query in ("MATCH (n) DELETE n", "MERGE (n:Test)", "CALL db.labels()"):
            with self.assertRaises(ValueError):
                validate_read_only_cypher(query)

    def test_cosine_similarity(self):
        self.assertAlmostEqual(_cosine_similarity([1.0, 0.0], [1.0, 0.0]), 1.0)
        self.assertAlmostEqual(_cosine_similarity([1.0, 0.0], [0.0, 1.0]), 0.0)

    def test_examples_use_current_geohazard_schema(self):
        path = ROOT / "data/input/cypher_examples.jsonl"
        examples = [json.loads(line) for line in path.read_text().splitlines() if line]
        self.assertGreaterEqual(len(examples), 70)
        combined = "\n".join(item["cypher"] for item in examples)
        for obsolete in ("Entity", "OCCURRED_IN", "HAS_OCCURRENCE_TIME", "HAS_DISASTER_TYPE"):
            self.assertNotIn(obsolete, combined)
        self.assertIn(":Hazard", combined)
        self.assertIn("project_key", combined)
        self.assertIn("__PROJECT_KEY__", combined)
        self.assertNotIn("geohazard_kg_demo_v01", combined)

    def test_central_prompt_declares_graph_boundaries(self):
        prompt = Config.CYPHER_GENERATION_PROMPT
        self.assertIn("Schema 优先原则", prompt)
        self.assertIn("子类 → 父类", prompt)
        self.assertIn("不包含具体历史灾害事件", prompt)
        self.assertIn("禁止 RETURN *", prompt)
        self.assertIn("__PROJECT_KEY__", prompt)
        self.assertIn("已经过业务 Schema 校验和 Neo4j 执行验证", prompt)
        self.assertIn("{entities}", prompt)
        self.assertNotIn("{schema}", prompt)

    def test_business_schema_contains_generation_rules(self):
        schema = (ROOT / "data/input/business_schema.md").read_text()
        self.assertIn("地质灾害概念知识图谱业务 Schema", schema)
        self.assertIn("project_key='__PROJECT_KEY__'", schema)
        self.assertIn("*1..5", schema)
        self.assertIn("非模块查询不得使用", schema)

    def test_entity_candidates_are_formatted_for_prompt(self):
        entity = RetrievedEntity(
            text="山体滑动",
            canonical_name="滑坡",
            entity_id="灾害-003",
            label="Hazard",
            entity_type="斜坡地质灾害类型",
            definition="测试定义",
            is_alias=True,
            score=0.91,
        )
        formatted = format_entities([entity])
        self.assertIn("canonical_name=滑坡", formatted)
        self.assertIn("entity_id=灾害-003", formatted)
        self.assertIn("label=Hazard", formatted)

    def test_example_project_key_placeholder_is_rendered(self):
        example = RetrievedExample(
            question="什么是滑坡？",
            cypher=(
                "MATCH (h:Hazard) WHERE h.project_key = '__PROJECT_KEY__' "
                "RETURN h.name LIMIT 1"
            ),
            score=0.9,
        )
        formatted = format_examples([example])
        self.assertIn(Config.GRAPH_PROJECT_KEY, formatted)
        self.assertNotIn("__PROJECT_KEY__", formatted)

    def test_extract_cypher_removes_markdown_fence(self):
        self.assertEqual(
            _extract_cypher("```cypher\nMATCH (n) RETURN n LIMIT 1\n```"),
            "MATCH (n) RETURN n LIMIT 1",
        )

    def test_query_error_triggers_single_correction(self):
        failed = "MATCH (n:Missing) RETURN n LIMIT 10"
        corrected = "MATCH (n:Hazard) RETURN n.name LIMIT 10"

        class FakeGraph:
            schema = "Node properties: Hazard {name: STRING}"

            def reset_execution_state(self):
                pass

            def execution_failure(self):
                return failed, RuntimeError("Unknown label Missing")

            def query(self, query):
                self.executed = query
                return [{"n.name": "滑坡"}]

        class FailingChain:
            def invoke(self, _):
                raise RuntimeError("Neo4j query failed")

        class CorrectingLLM:
            def invoke(self, _):
                return SimpleNamespace(content=corrected)

        service = object.__new__(GraphCypherService)
        service.graph = FakeGraph()
        result = service._invoke_chain_with_query_retry(
            chain=FailingChain(),
            llm=CorrectingLLM(),
            chain_input={"query": "测试", "examples": "无", "entities": "无"},
            question="测试",
            examples_text="无",
            entities_text="无",
            request_id="test-retry",
        )
        self.assertEqual(result[0], corrected)
        self.assertEqual(result[1], [{"n.name": "滑坡"}])
        self.assertTrue(result[2])
        self.assertEqual(result[3], failed)


if __name__ == "__main__":
    unittest.main()

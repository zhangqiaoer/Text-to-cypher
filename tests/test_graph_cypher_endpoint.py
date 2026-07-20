import unittest
import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import src.api_server as api_server
from src.embedding_retriever import _cosine_similarity
from src.graph_cypher_service import validate_read_only_cypher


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
        self.assertGreaterEqual(len(examples), 10)
        combined = "\n".join(item["cypher"] for item in examples)
        for obsolete in ("Entity", "OCCURRED_IN", "HAS_OCCURRENCE_TIME", "HAS_DISASTER_TYPE"):
            self.assertNotIn(obsolete, combined)
        self.assertIn(":Hazard", combined)


if __name__ == "__main__":
    unittest.main()

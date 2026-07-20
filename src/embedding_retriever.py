"""Embedding retrieval backed by ChromaDB in production and memory in tests."""

from __future__ import annotations

import hashlib
import json
import math
import os
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Protocol

from src.utils import get_env_variable, get_project_root


def _parse_bool(value: str, default: bool = False) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default


def _resolve_path(raw_path: str) -> Path:
    path = Path(raw_path).expanduser()
    return path if path.is_absolute() else get_project_root() / path


def _load_examples(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as file:
        if path.suffix.lower() == ".jsonl":
            payload = [
                json.loads(line)
                for raw_line in file
                if (line := raw_line.strip()) and not line.startswith("#")
            ]
        else:
            payload = json.load(file)
    return [
        {"question": str(item["question"]), "cypher": str(item["cypher"])}
        for item in payload
        if item.get("question") and item.get("cypher")
    ]


@dataclass(frozen=True)
class RetrievedExample:
    question: str
    cypher: str
    score: float

    def public_dict(self) -> dict:
        return {
            "question": self.question,
            "cypher": self.cypher,
            "score": round(self.score, 6),
        }


class ExampleRetriever(Protocol):
    backend: str

    def retrieve(self, question: str) -> list[RetrievedExample]: ...
    def count(self) -> int: ...
    def close(self) -> None: ...


class EmbeddingClient:
    def __init__(self) -> None:
        self.base_url = get_env_variable("EMBED_BASE_URL").rstrip("/")
        self.api_key = get_env_variable("EMBED_API_KEY", default="empty")
        self.model = get_env_variable("EMBED_MODEL_NAME", default="bge-m3")
        self.expected_dimension = int(os.getenv("EMBEDDING_DIM", "1024"))
        self.timeout = float(os.getenv("EMBED_TIMEOUT_SECONDS", "15"))

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        request = urllib.request.Request(
            f"{self.base_url}/embeddings",
            data=json.dumps({"model": self.model, "input": texts}).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            payload = json.load(response)
        data = sorted(payload.get("data", []), key=lambda item: item.get("index", 0))
        vectors = [item["embedding"] for item in data]
        if len(vectors) != len(texts):
            raise RuntimeError("Embedding API returned an unexpected vector count.")
        if any(len(vector) != self.expected_dimension for vector in vectors):
            raise RuntimeError(
                f"Embedding dimension does not match {self.expected_dimension}."
            )
        return vectors


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


class _RetrieverSettings:
    def __init__(self) -> None:
        self.top_k = max(0, int(os.getenv("EMBED_RETRIEVAL_TOP_K", "3")))
        self.min_score = float(os.getenv("EMBED_RETRIEVAL_MIN_SCORE", "0.35"))
        self.examples_path = _resolve_path(
            os.getenv("CYPHER_EXAMPLES_PATH", "data/input/cypher_examples.jsonl")
        )


class MemoryExampleRetriever:
    """Test-only in-memory implementation."""

    backend = "memory"

    def __init__(self) -> None:
        self.settings = _RetrieverSettings()
        self.embedding = EmbeddingClient()
        self._examples: list[dict[str, str]] | None = None
        self._vectors: list[list[float]] | None = None
        self._lock = RLock()

    def _ensure_index(self) -> None:
        if self._examples is not None and self._vectors is not None:
            return
        with self._lock:
            if self._examples is not None and self._vectors is not None:
                return
            self._examples = _load_examples(self.settings.examples_path)
            self._vectors = self.embedding.embed(
                [item["question"] for item in self._examples]
            ) if self._examples else []

    def retrieve(self, question: str) -> list[RetrievedExample]:
        if self.settings.top_k == 0:
            return []
        self._ensure_index()
        if not self._examples or not self._vectors:
            return []
        query_vector = self.embedding.embed([question])[0]
        ranked = sorted(
            (
                RetrievedExample(
                    question=item["question"],
                    cypher=item["cypher"],
                    score=_cosine_similarity(query_vector, vector),
                )
                for item, vector in zip(self._examples, self._vectors)
            ),
            key=lambda item: item.score,
            reverse=True,
        )
        return [
            item for item in ranked if item.score >= self.settings.min_score
        ][: self.settings.top_k]

    def count(self) -> int:
        self._ensure_index()
        return len(self._examples or [])

    def close(self) -> None:
        pass


class ChromaExampleRetriever:
    """Persistent ChromaDB collection used by the production service."""

    backend = "chroma"

    def __init__(self) -> None:
        import chromadb

        self.settings = _RetrieverSettings()
        self.embedding = EmbeddingClient()
        self.persist_path = _resolve_path(
            os.getenv("CHROMADB_PATH", "chromadb_data")
        )
        self.persist_path.mkdir(parents=True, exist_ok=True)
        self.client = chromadb.PersistentClient(path=str(self.persist_path))
        self.collection = self.client.get_or_create_collection(
            name=os.getenv("CHROMADB_COLLECTION", "cypher_examples"),
            metadata={"hnsw:space": "cosine"},
        )
        if _parse_bool(os.getenv("CHROMADB_SEED_ON_START", "false"), False):
            self._seed_examples()

    def _seed_examples(self) -> None:
        examples = _load_examples(self.settings.examples_path)
        if not examples:
            return
        ids = [
            hashlib.sha256(item["question"].strip().encode("utf-8")).hexdigest()
            for item in examples
        ]
        embeddings = self.embedding.embed([item["question"] for item in examples])
        self.collection.upsert(
            ids=ids,
            documents=[item["question"] for item in examples],
            metadatas=examples,
            embeddings=embeddings,
        )

    def retrieve(self, question: str) -> list[RetrievedExample]:
        if self.settings.top_k == 0 or self.collection.count() == 0:
            return []
        result = self.collection.query(
            query_embeddings=[self.embedding.embed([question])[0]],
            n_results=min(self.settings.top_k, self.collection.count()),
            include=["metadatas", "distances"],
        )
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        examples = []
        for metadata, distance in zip(metadatas, distances):
            score = 1.0 - float(distance)
            if metadata and score >= self.settings.min_score:
                examples.append(
                    RetrievedExample(
                        question=str(metadata["question"]),
                        cypher=str(metadata["cypher"]),
                        score=score,
                    )
                )
        return examples

    def count(self) -> int:
        return self.collection.count()

    def close(self) -> None:
        self.collection = None
        self.client = None


def create_example_retriever() -> ExampleRetriever:
    backend = os.getenv("RETRIEVER_BACKEND", "chroma").strip().lower()
    if backend == "chroma":
        return ChromaExampleRetriever()
    if backend == "memory":
        return MemoryExampleRetriever()
    raise ValueError("RETRIEVER_BACKEND must be 'chroma' or 'memory'.")


def format_examples(examples: list[RetrievedExample]) -> str:
    if not examples:
        return "无"
    return "\n\n".join(
        f"用户问题：{item.question}\nCypher：{item.cypher}" for item in examples
    )

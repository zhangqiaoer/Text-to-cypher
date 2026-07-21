"""Embedding retrieval backed by ChromaDB in production and memory in tests."""

from __future__ import annotations

import hashlib
import json
import math
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Protocol

from src.config import Config
from src.utils import get_project_root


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


@dataclass(frozen=True)
class RetrievedEntity:
    text: str
    canonical_name: str
    entity_id: str
    label: str
    entity_type: str
    definition: str
    is_alias: bool
    score: float

    def public_dict(self) -> dict:
        return {
            "text": self.text,
            "canonical_name": self.canonical_name,
            "entity_id": self.entity_id,
            "label": self.label,
            "entity_type": self.entity_type,
            "definition": self.definition,
            "is_alias": self.is_alias,
            "score": round(self.score, 6),
        }


class ExampleRetriever(Protocol):
    backend: str

    def retrieve(self, question: str) -> list[RetrievedExample]: ...
    def count(self) -> int: ...
    def close(self) -> None: ...


class EntityRetriever(Protocol):
    backend: str

    def retrieve(self, question: str) -> list[RetrievedEntity]: ...
    def count(self) -> int: ...
    def close(self) -> None: ...


class EmbeddingClient:
    def __init__(self) -> None:
        if not Config.EMBEDDING_API_BASE:
            raise EnvironmentError("EMBED_BASE_URL is required")
        self.base_url = Config.EMBEDDING_API_BASE.rstrip("/")
        self.api_key = Config.EMBEDDING_API_KEY
        self.model = Config.EMBEDDING_MODEL
        self.expected_dimension = Config.EMBEDDING_DIMENSION
        self.timeout = Config.EMBEDDING_TIMEOUT_SECONDS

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
        self.top_k = Config.RETRIEVAL_TOP_K
        self.min_score = Config.RETRIEVAL_MIN_SCORE
        self.examples_path = _resolve_path(Config.CYPHER_EXAMPLES_PATH)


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
        self.persist_path = _resolve_path(Config.CHROMADB_PATH)
        self.persist_path.mkdir(parents=True, exist_ok=True)
        self.client = chromadb.PersistentClient(path=str(self.persist_path))
        self.collection = self.client.get_or_create_collection(
            name=Config.CHROMADB_COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )
        if Config.CHROMADB_SEED_ON_START:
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


def _load_entities(path: Path) -> list[dict]:
    if not path.exists():
        return []
    entities = []
    with path.open(encoding="utf-8") as file:
        for raw_line in file:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            item = json.loads(line)
            if item.get("text") and item.get("canonical_name"):
                entities.append(item)
    return entities


def _entity_from_metadata(metadata: dict, score: float) -> RetrievedEntity:
    return RetrievedEntity(
        text=str(metadata.get("text", "")),
        canonical_name=str(metadata.get("canonical_name", "")),
        entity_id=str(metadata.get("entity_id", "")),
        label=str(metadata.get("label", "")),
        entity_type=str(metadata.get("entity_type", "")),
        definition=str(metadata.get("definition", "")),
        is_alias=bool(metadata.get("is_alias", False)),
        score=score,
    )


class ChromaEntityRetriever:
    backend = "chroma"

    def __init__(self) -> None:
        import chromadb

        self.embedding = EmbeddingClient()
        self.persist_path = _resolve_path(Config.CHROMADB_PATH)
        self.client = chromadb.PersistentClient(path=str(self.persist_path))
        self.collection = self.client.get_or_create_collection(
            name=Config.CHROMADB_ENTITY_COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )

    def retrieve(self, question: str) -> list[RetrievedEntity]:
        count = self.collection.count()
        if Config.ENTITY_RETRIEVAL_TOP_K == 0 or count == 0:
            return []
        result = self.collection.query(
            query_embeddings=[self.embedding.embed([question])[0]],
            n_results=min(Config.ENTITY_RETRIEVAL_TOP_K, count),
            include=["metadatas", "distances"],
        )
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        return [
            _entity_from_metadata(metadata, 1.0 - float(distance))
            for metadata, distance in zip(metadatas, distances)
            if metadata
        ]

    def count(self) -> int:
        return self.collection.count()

    def close(self) -> None:
        self.collection = None
        self.client = None


class MemoryEntityRetriever:
    """Test-only entity index loaded lazily from JSONL."""

    backend = "memory"

    def __init__(self) -> None:
        self.embedding = EmbeddingClient()
        self.path = _resolve_path(Config.ENTITY_DICT_PATH)
        self._entities: list[dict] | None = None
        self._vectors: list[list[float]] | None = None
        self._lock = RLock()

    def _ensure_index(self) -> None:
        if self._entities is not None:
            return
        with self._lock:
            if self._entities is not None:
                return
            self._entities = _load_entities(self.path)
            self._vectors = self.embedding.embed(
                [str(item["text"]) for item in self._entities]
            ) if self._entities else []

    def retrieve(self, question: str) -> list[RetrievedEntity]:
        self._ensure_index()
        if not self._entities or not self._vectors:
            return []
        query_vector = self.embedding.embed([question])[0]
        ranked = sorted(
            (
                _entity_from_metadata(
                    item, _cosine_similarity(query_vector, vector)
                )
                for item, vector in zip(self._entities, self._vectors)
            ),
            key=lambda item: item.score,
            reverse=True,
        )
        return ranked[: Config.ENTITY_RETRIEVAL_TOP_K]

    def count(self) -> int:
        self._ensure_index()
        return len(self._entities or [])

    def close(self) -> None:
        pass


def create_example_retriever() -> ExampleRetriever:
    backend = Config.RETRIEVER_BACKEND
    if backend == "chroma":
        return ChromaExampleRetriever()
    if backend == "memory":
        return MemoryExampleRetriever()
    raise ValueError("RETRIEVER_BACKEND must be 'chroma' or 'memory'.")


def create_entity_retriever() -> EntityRetriever:
    if Config.RETRIEVER_BACKEND == "chroma":
        return ChromaEntityRetriever()
    if Config.RETRIEVER_BACKEND == "memory":
        return MemoryEntityRetriever()
    raise ValueError("RETRIEVER_BACKEND must be 'chroma' or 'memory'.")


def format_examples(examples: list[RetrievedExample]) -> str:
    if not examples:
        return "无"
    return "\n\n".join(
        (
            f"用户问题：{item.question}\nCypher："
            f"{item.cypher.replace('__PROJECT_KEY__', Config.GRAPH_PROJECT_KEY)}"
        )
        for item in examples
    )


def format_entities(entities: list[RetrievedEntity]) -> str:
    if not entities:
        return "无"
    return "\n".join(
        (
            f"- text={item.text}; canonical_name={item.canonical_name}; "
            f"entity_id={item.entity_id}; label={item.label}; "
            f"entity_type={item.entity_type}; score={item.score:.6f}; "
            f"definition={item.definition}"
        )
        for item in entities
    )

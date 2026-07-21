#!/usr/bin/env python3
"""Synchronize Question-Cypher examples and entity dictionary to ChromaDB."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")

from src.config import Config
from src.embedding_retriever import EmbeddingClient


def _id(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _path(raw_path: str) -> Path:
    path = Path(raw_path).expanduser()
    return path if path.is_absolute() else ROOT / path


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        raise FileNotFoundError(f"文件不存在: {path}")
    records = []
    with path.open(encoding="utf-8") as file:
        for line_number, raw_line in enumerate(file, 1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path} 第 {line_number} 行 JSON 错误: {exc}") from exc
    return records


def _sync_collection(collection, ids: list[str], sync: bool) -> int:
    if not sync:
        return 0
    existing_ids = set(collection.get().get("ids", []))
    stale_ids = sorted(existing_ids - set(ids))
    if stale_ids:
        collection.delete(ids=stale_ids)
    return len(stale_ids)


def _batches(records: list[dict], size: int = 64):
    for start in range(0, len(records), size):
        yield records[start : start + size]


def seed_examples(client, embedding: EmbeddingClient, sync: bool) -> None:
    records = _read_jsonl(_path(Config.CYPHER_EXAMPLES_JSONL_PATH))
    examples = []
    seen = set()
    for line_number, item in enumerate(records, 1):
        question = str(item.get("question", "")).strip()
        cypher = str(item.get("cypher", "")).strip()
        if not question or not cypher:
            raise ValueError(f"样例第 {line_number} 行缺少 question 或 cypher")
        if question in seen:
            raise ValueError(f"样例问题重复: {question}")
        seen.add(question)
        examples.append({"question": question, "cypher": cypher})

    collection = client.get_or_create_collection(
        name=Config.CHROMADB_COLLECTION, metadata={"hnsw:space": "cosine"}
    )
    ids = [_id(item["question"]) for item in examples]
    for batch in _batches(examples):
        collection.upsert(
            ids=[_id(item["question"]) for item in batch],
            documents=[item["question"] for item in batch],
            metadatas=batch,
            embeddings=embedding.embed([item["question"] for item in batch]),
        )
    deleted = _sync_collection(collection, ids, sync)
    print(
        f"Question-Cypher: source={len(examples)}, deleted={deleted}, "
        f"collection={collection.count()}"
    )


def seed_entities(client, embedding: EmbeddingClient, sync: bool) -> None:
    records = _read_jsonl(_path(Config.ENTITY_DICT_PATH))
    entities = []
    for line_number, item in enumerate(records, 1):
        text = str(item.get("text", "")).strip()
        canonical_name = str(item.get("canonical_name", "")).strip()
        entity_id = str(item.get("entity_id", "")).strip()
        label = str(item.get("label", "")).strip()
        if not text or not canonical_name or not entity_id or not label:
            raise ValueError(
                f"实体第 {line_number} 行缺少 text/canonical_name/entity_id/label"
            )
        entities.append(
            {
                "text": text,
                "canonical_name": canonical_name,
                "entity_id": entity_id,
                "label": label,
                "entity_type": str(item.get("entity_type", "")),
                "definition": str(item.get("definition", "")),
                "is_alias": bool(item.get("is_alias", False)),
            }
        )

    collection = client.get_or_create_collection(
        name=Config.CHROMADB_ENTITY_COLLECTION,
        metadata={"hnsw:space": "cosine"},
    )
    ids = [_id(item["entity_id"], item["text"]) for item in entities]
    for batch in _batches(entities):
        collection.upsert(
            ids=[_id(item["entity_id"], item["text"]) for item in batch],
            documents=[item["text"] for item in batch],
            metadatas=batch,
            embeddings=embedding.embed([item["text"] for item in batch]),
        )
    deleted = _sync_collection(collection, ids, sync)
    print(
        f"Entity dictionary: source={len(entities)}, deleted={deleted}, "
        f"collection={collection.count()}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="同步向量检索数据到 ChromaDB")
    parser.add_argument(
        "--target", choices=("all", "examples", "entities"), default="all"
    )
    parser.add_argument("--sync", action="store_true", help="删除源文件中已移除的记录")
    args = parser.parse_args()

    import chromadb

    persist_path = _path(Config.CHROMADB_PATH)
    persist_path.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(persist_path))
    embedding = EmbeddingClient()
    if args.target in {"all", "examples"}:
        seed_examples(client, embedding, args.sync)
    if args.target in {"all", "entities"}:
        seed_entities(client, embedding, args.sync)


if __name__ == "__main__":
    main()

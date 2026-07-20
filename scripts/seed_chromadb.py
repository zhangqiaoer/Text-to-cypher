#!/usr/bin/env python3
"""Import question/Cypher examples into the persistent ChromaDB collection."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.embedding_retriever import EmbeddingClient


def example_id(question: str) -> str:
    """Keep the ID stable when only the corresponding Cypher changes."""
    return hashlib.sha256(question.strip().encode("utf-8")).hexdigest()


def load_jsonl(path: Path) -> list[dict[str, str]]:
    examples: list[dict[str, str]] = []
    seen_questions: set[str] = set()
    with path.open(encoding="utf-8") as file:
        for line_number, raw_line in enumerate(file, 1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"第 {line_number} 行不是合法 JSON: {exc}") from exc
            question = str(item.get("question", "")).strip()
            cypher = str(item.get("cypher", "")).strip()
            if not question or not cypher:
                raise ValueError(f"第 {line_number} 行必须包含 question 和 cypher")
            if question in seen_questions:
                raise ValueError(f"第 {line_number} 行问题重复: {question}")
            seen_questions.add(question)
            examples.append({"question": question, "cypher": cypher})
    return examples


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="同步 Text-to-Cypher 样例到 ChromaDB")
    parser.add_argument(
        "--file",
        default=os.getenv(
            "CYPHER_EXAMPLES_JSONL_PATH", "data/input/cypher_examples.jsonl"
        ),
        help="一行一条样例的 JSONL 文件",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="删除 ChromaDB 中已不在源文件里的样例",
    )
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help="允许空文件；与 --sync 同用会清空集合",
    )
    return parser.parse_args()


def main() -> None:
    load_dotenv(ROOT / ".env")
    args = parse_args()
    source = Path(args.file).expanduser()
    if not source.is_absolute():
        source = ROOT / source
    if not source.exists():
        raise FileNotFoundError(f"样例文件不存在: {source}")

    examples = load_jsonl(source)
    if not examples and not args.allow_empty:
        raise ValueError("样例文件为空；如确需空集合，请显式添加 --allow-empty")

    import chromadb

    persist_path = Path(os.getenv("CHROMADB_PATH", "chromadb_data"))
    if not persist_path.is_absolute():
        persist_path = ROOT / persist_path
    persist_path.mkdir(parents=True, exist_ok=True)
    collection_name = os.getenv("CHROMADB_COLLECTION", "cypher_examples")
    collection = chromadb.PersistentClient(path=str(persist_path)).get_or_create_collection(
        name=collection_name,
        metadata={"hnsw:space": "cosine"},
    )

    ids = [example_id(item["question"]) for item in examples]
    if examples:
        embeddings = EmbeddingClient().embed(
            [item["question"] for item in examples]
        )
        collection.upsert(
            ids=ids,
            documents=[item["question"] for item in examples],
            metadatas=examples,
            embeddings=embeddings,
        )

    deleted = 0
    if args.sync:
        existing_ids = set(collection.get().get("ids", []))
        stale_ids = sorted(existing_ids - set(ids))
        if stale_ids:
            collection.delete(ids=stale_ids)
            deleted = len(stale_ids)

    print(
        f"同步完成: source={len(examples)}, deleted={deleted}, "
        f"collection={collection.count()}, name={collection_name}"
    )


if __name__ == "__main__":
    main()

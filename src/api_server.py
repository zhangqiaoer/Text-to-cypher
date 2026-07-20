#!/usr/bin/env python3
"""FastAPI service for natural-language Neo4j queries."""

import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from functools import partial
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, field_validator

from src.graph_cypher_service import (
    close_graph_cypher_service,
    get_graph_cypher_service,
)
from src.logger import setup_logging
from src.utils import get_env_variable

load_dotenv()
logger = logging.getLogger(__name__)
MAX_QUERY_LENGTH = max(1, int(os.getenv("MAX_QUERY_LENGTH", "10000")))


@asynccontextmanager
async def lifespan(_: FastAPI):
    setup_logging(console=True)
    yield
    close_graph_cypher_service()


app = FastAPI(lifespan=lifespan)


def _parse_bool(value: str, default: bool = False) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default


cors_origins = [
    origin.strip()
    for origin in get_env_variable(
        "CORS_ALLOWED_ORIGINS", default="http://localhost:8000"
    ).split(",")
    if origin.strip()
]
cors_allow_credentials = _parse_bool(
    get_env_variable("CORS_ALLOW_CREDENTIALS", default="false")
)
if cors_allow_credentials and "*" in cors_origins:
    raise RuntimeError(
        "CORS_ALLOWED_ORIGINS cannot contain '*' when credentials are enabled."
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins or ["http://localhost:8000"],
    allow_credentials=cors_allow_credentials,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "Accept"],
)


class QueryRequest(BaseModel):
    query: str
    session_id: Optional[str] = None

    @field_validator("query")
    @classmethod
    def query_not_empty(cls, value: str) -> str:
        query = value.strip()
        if not query:
            raise ValueError("Query cannot be empty")
        if len(query) > MAX_QUERY_LENGTH:
            raise ValueError(f"Query cannot exceed {MAX_QUERY_LENGTH} characters")
        return query


@app.get("/health", tags=["ops"])
async def health_check():
    return {"status": "healthy"}


@app.get("/ready", tags=["ops"])
async def readiness_check():
    try:
        return {"ready": True, **get_graph_cypher_service().schema_summary()}
    except Exception:
        logger.exception("Readiness check failed")
        raise HTTPException(status_code=503, detail="Service is not ready")


@app.get("/api/schema", tags=["schema"])
async def fetch_schema():
    try:
        return get_graph_cypher_service().structured_schema()
    except Exception:
        logger.exception("Schema fetch failed")
        raise HTTPException(status_code=500, detail="Neo4j schema unavailable")


@app.post("/api/ask", tags=["graph-cypher"])
async def ask(req: QueryRequest):
    request_id = str(uuid.uuid4())
    try:
        service = get_graph_cypher_service()
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None, partial(service.ask, req.query, request_id)
        )
        return {"request_id": request_id, "question": req.query, **result}
    except ValueError as exc:
        logger.warning("Rejected generated Cypher: %s", exc)
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logger.exception("Graph Cypher request failed; request_id=%s", request_id)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to process query. request_id={request_id}",
        )

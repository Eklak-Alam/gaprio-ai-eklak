"""The composition root: every long-lived dependency is built here, once, from settings.

API and worker both call `build()`. Tests build the pieces directly with fakes instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.apps.registry import AppRegistry, registry
from app.ask.memory import ConversationMemory
from app.ask.service import AskDeps, AskService
from app.brain.finder import Finder
from app.brain.reader import LiveReader
from app.brain.service import Brain
from app.core.config import Settings
from app.core.logging import get_logger
from app.core.redis import close_redis, get_redis
from app.integrations.backend import BackendClient
from app.integrations.corsair import CorsairRetrieval
from app.integrations.index.embeddings import Embeddings
from app.integrations.index.graph import GraphIndex
from app.integrations.index.weaviate import WeaviateIndex
from app.integrations.llm import LLM
from app.planning.planner import Planner
from app.proactive.context import ContextBuilder
from app.proactive.digest import Digest
from app.proactive.learning import Learning
from app.proactive.limits import Limits
from app.proactive.pipeline import Pipeline
from app.proactive.stats import Stats
from app.tools.catalogue import ToolCatalogue

logger = get_logger("container")


@dataclass
class Container:
    settings: Settings
    http: httpx.AsyncClient
    redis: Any
    registry: AppRegistry
    backend: BackendClient
    corsair: CorsairRetrieval
    llm: LLM
    graph: GraphIndex
    brain: Brain
    catalogue: ToolCatalogue
    planner: Planner
    ask: AskService
    learning: Learning
    digest: Digest
    stats: Stats
    pipeline: Pipeline

    async def close(self) -> None:
        await self.http.aclose()
        await self.graph.close()
        await close_redis()


def _neo4j_driver(s: Settings) -> Any:
    if not s.neo4j_uri:
        return None
    try:
        from neo4j import AsyncGraphDatabase

        return AsyncGraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_username, s.neo4j_password))
    except Exception as exc:  # a bad URI must not stop Ask: the graph is one of several finders
        logger.warning("neo4j disabled: %s", type(exc).__name__)
        return None


def build(s: Settings) -> Container:
    http = httpx.AsyncClient(timeout=s.http_timeout_seconds, limits=httpx.Limits(max_connections=100, max_keepalive_connections=20))
    redis = get_redis(s.redis_url)
    backend = BackendClient(http, s.backend_url, s.service_token, tools_cache_seconds=s.tools_cache_seconds)
    corsair = CorsairRetrieval(http, s.corsair_url)
    llm = LLM(
        small=s.model_small,
        large=s.model_large,
        api_keys={"deepseek": s.deepseek_api_key, "openai": s.openai_api_key, "anthropic": s.anthropic_api_key},
        timeout_seconds=s.model_timeout_seconds,
        max_retries=s.model_max_retries,
        redis=redis,
    )
    embeddings = Embeddings(http, s.embeddings_url)
    graph = GraphIndex(_neo4j_driver(s), s.neo4j_database)
    vectors = WeaviateIndex(http, s.weaviate_url, embeddings)
    brain = Brain(
        finder=Finder(registry=registry, graph=graph, vectors=vectors, corsair=corsair, index_timeout=s.index_timeout_seconds),
        reader=LiveReader(registry=registry, corsair=corsair, concurrency=s.ask_read_concurrency),
        embeddings=embeddings,
        max_records=s.ask_max_records,
    )
    catalogue = ToolCatalogue(backend, registry)
    planner = Planner(llm=llm, registry=registry)
    memory = ConversationMemory(redis, s.ask_memory_turns)
    ask = AskService(
        AskDeps(settings=s, backend=backend, brain=brain, llm=llm, registry=registry, catalogue=catalogue, planner=planner, memory=memory)
    )
    learning, digest, stats = Learning(redis), Digest(redis), Stats(redis)
    pipeline = Pipeline(
        settings=s,
        registry=registry,
        llm=llm,
        backend=backend,
        catalogue=catalogue,
        planner=planner,
        context=ContextBuilder(registry=registry, backend=backend, graph=graph, learning=learning),
        limits=Limits(redis, cards_per_day=s.proactive_cards_per_member_day, cooldown_minutes=s.proactive_thread_cooldown_minutes),
        learning=learning,
        digest=digest,
        stats=stats,
    )
    return Container(
        settings=s,
        http=http,
        redis=redis,
        registry=registry,
        backend=backend,
        corsair=corsair,
        llm=llm,
        graph=graph,
        brain=brain,
        catalogue=catalogue,
        planner=planner,
        ask=ask,
        learning=learning,
        digest=digest,
        stats=stats,
        pipeline=pipeline,
    )

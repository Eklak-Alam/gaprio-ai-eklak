"""Neo4j reads over the graph gaprio-etl writes (gaprio-neo4j). Read-only; pointers and facts only.

Every query filters by tenant and by the visibility rule: shared records, or records the member
owns or synced (`viewerIds`). People are joined across apps through CanonicalPerson / ACCOUNT_OF /
SAME_AS, so "Ravi" finds his Slack, Gmail and Jira accounts alike.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

VISIBLE = (
    "(n.visibility IS NULL OR n.visibility <> 'private' OR n.ownerUserId = $me "
    "OR $me IN coalesce(n.viewerIds, [])) AND coalesce(n.lifecycle, '') <> 'deleted' "
    "AND coalesce(n.stub, false) = false"
)
RECORD_LABELS = ["EmailThread", "Message", "Channel", "Task", "File", "Meeting", "ActionItem", "Event", "Issue", "PullRequest"]
PERSON_LINKS = [
    "ASSIGNED_TO",
    "AUTHORED",
    "SENT",
    "RECEIVED",
    "OWNS",
    "EDITED",
    "ATTENDED",
    "ORGANIZED",
    "INVITED_TO",
    "SPOKE_IN",
    "MEMBER_OF",
    "FOLLOWS",
]
RETURN_HIT = (
    "n.id AS gaprio_id, n.source AS source, n.sourceId AS source_id, n.entityType AS entity_type, "
    "n.title AS title, n.visibility AS visibility, n.ownerUserId AS owner_id, "
    "coalesce(n.viewerIds, []) AS viewer_ids, toString(coalesce(n.lastActivityAt, n.updatedAt, n.createdAt)) AS at"
)
WHEN = "coalesce(n.lastActivityAt, n.createdAt, n.updatedAt)"
STAMP = "%Y-%m-%dT%H:%M:%S"


@dataclass(frozen=True)
class Listing:
    """A structured "newest/next/mine/in this window" lookup, built from query understanding."""

    labels: tuple[str, ...]
    since: datetime | None = None
    until: datetime | None = None
    upcoming: bool = False
    mine: bool = False
    open_only: bool = False
    limit: int = 10


class GraphIndex:
    def __init__(self, driver: Any, database: str = "neo4j") -> None:
        self.driver = driver
        self.database = database

    @property
    def enabled(self) -> bool:
        return self.driver is not None

    async def close(self) -> None:
        if self.driver is not None:
            await self.driver.close()

    async def _run(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        records, _, _ = await self.driver.execute_query(cypher, params, database_=self.database, routing_="r")
        return [dict(r) for r in records]

    # ── Finding records ──────────────────────────────────────────────────────────────────────
    async def search(
        self, words: list[str], *, tenant_id: str, user_id: str, etl_sources: list[str], limit: int = 15
    ) -> list[dict[str, Any]]:
        """Records linked to people named in the question, plus records whose title matches."""
        if not words or not etl_sources:
            return []
        cypher = f"""
            CALL {{
              MATCH (x {{tenantId: $t}}) WHERE (x:Person OR x:CanonicalPerson)
                AND any(w IN $words WHERE toLower(coalesce(x.name, '')) CONTAINS w
                        OR toLower(coalesce(x.email, '')) STARTS WITH w)
              OPTIONAL MATCH (x)<-[:ACCOUNT_OF]-(acct:Person)
              WITH collect(DISTINCT x) + collect(DISTINCT acct) AS people
              UNWIND people AS p
              MATCH (p)-[r]->(n {{tenantId: $t}})
              WHERE type(r) IN $links AND labels(n)[0] IN $labels
              RETURN n, 2 AS weight
              UNION
              MATCH (n {{tenantId: $t}}) WHERE labels(n)[0] IN $labels
                AND any(w IN $words WHERE toLower(coalesce(n.title, n.name, '')) CONTAINS w)
              RETURN n, 1 AS weight
            }}
            WITH n, max(weight) AS weight WHERE n.source IN $sources AND {VISIBLE}
            RETURN {RETURN_HIT}, weight
            ORDER BY weight DESC, {WHEN} DESC
            LIMIT $limit
        """
        rows = await self._run(
            cypher,
            {
                "t": tenant_id,
                "me": user_id,
                "words": words,
                "links": PERSON_LINKS,
                "labels": RECORD_LABELS,
                "sources": etl_sources,
                "limit": limit,
            },
        )
        return [{**r, "method": "graph", "score": float(r.get("weight") or 1)} for r in rows]

    async def listing(self, spec: Listing, *, tenant_id: str, user_id: str, etl_sources: list[str]) -> list[dict[str, Any]]:
        """Exact, date-ordered records ("my last meeting", "open tasks assigned to me")."""
        if not spec.labels or not etl_sources:
            return []
        mine = (
            "CASE WHEN labels(n)[0] IN ['Task', 'ActionItem'] THEN "
            "EXISTS { MATCH (p:Person)-[:SAME_AS|ACCOUNT_OF*0..2]-(a:Person)-[:ASSIGNED_TO]->(n) "
            "WHERE $me IN coalesce(p.connectedBy, []) } "
            "ELSE (n.ownerUserId = $me OR EXISTS { MATCH (p:Person)-[r]->(n) "
            "WHERE type(r) IN $links AND $me IN coalesce(p.connectedBy, []) }) END"
        )
        order = "ASC" if spec.upcoming else "DESC"
        cypher = f"""
            MATCH (n {{tenantId: $t}})
            WHERE labels(n)[0] IN $labels AND n.source IN $sources AND {VISIBLE}
              AND ($since IS NULL OR {WHEN} >= $since)
              AND ($until IS NULL OR {WHEN} < $until)
              AND (NOT $mine OR {mine})
              AND (NOT $open OR NOT toString(coalesce(n.m_completed, '0')) IN ['1', 'true', 'True'])
            RETURN {RETURN_HIT}
            ORDER BY {WHEN} {order}
            LIMIT $limit
        """
        rows = await self._run(
            cypher,
            {
                "t": tenant_id,
                "me": user_id,
                "labels": list(spec.labels),
                "sources": etl_sources,
                "links": PERSON_LINKS,
                "since": spec.since.astimezone(UTC).strftime(STAMP) if spec.since else None,
                "until": spec.until.astimezone(UTC).strftime(STAMP) if spec.until else None,
                "mine": spec.mine,
                "open": spec.open_only,
                "limit": spec.limit * (2 if len(etl_sources) > 1 else 1),
            },
        )
        return _fair_by_source([{**r, "method": "listing", "score": 1.0} for r in rows])[: spec.limit]

    # ── Facts for context and slot resolution ───────────────────────────────────────────────
    async def people(self, names: list[str], *, tenant_id: str, limit: int = 8) -> list[dict[str, Any]]:
        """People matching names, with every email/handle known across their joined accounts."""
        if not names:
            return []
        cypher = """
            MATCH (x {tenantId: $t}) WHERE (x:Person OR x:CanonicalPerson)
              AND any(w IN $names WHERE toLower(coalesce(x.name, '')) CONTAINS w
                      OR toLower(coalesce(x.email, '')) STARTS WITH w)
              AND coalesce(x.category, '') <> 'system'
            OPTIONAL MATCH (x)-[:ACCOUNT_OF|SAME_AS*0..2]-(acct:Person)
            WITH x, collect(DISTINCT acct) AS accts
            RETURN coalesce(x.canonicalId, x.id) AS person_id, x.name AS name,
                   [a IN accts WHERE a.email IS NOT NULL | a.email] + CASE WHEN x.email IS NULL THEN [] ELSE [x.email] END AS emails,
                   [a IN accts | a.source + ':' + coalesce(a.sourceId, a.id)] AS accounts
            LIMIT $limit
        """
        rows = await self._run(cypher, {"t": tenant_id, "names": [n.casefold() for n in names], "limit": limit})
        out = []
        for r in rows:
            emails = sorted({e for e in r.get("emails") or [] if isinstance(e, str) and "@" in e})
            out.append({**r, "emails": emails})
        return out

    async def neighbourhood(
        self, *, tenant_id: str, user_id: str, etl_source: str, source_id: str, limit: int = 12
    ) -> list[dict[str, Any]]:
        """Records one hop from a record (its thread, parent, linked records), visible to the member."""
        cypher = f"""
            MATCH (s {{tenantId: $t, source: $src, sourceId: $sid}})
            MATCH (s)-[r]-(n {{tenantId: $t}})
            WHERE labels(n)[0] IN $labels AND {VISIBLE}
            RETURN {RETURN_HIT}, type(r) AS relation
            ORDER BY {WHEN} DESC
            LIMIT $limit
        """
        rows = await self._run(
            cypher,
            {"t": tenant_id, "me": user_id, "src": etl_source, "sid": source_id, "labels": RECORD_LABELS, "limit": limit},
        )
        return [{**r, "method": "graph", "score": 1.0} for r in rows]

    async def open_work(
        self, *, tenant_id: str, user_id: str, words: list[str], etl_sources: list[str], limit: int = 8
    ) -> list[dict[str, Any]]:
        """Open tasks/issues related to some words (to see if a task already exists)."""
        if not words or not etl_sources:
            return []
        cypher = f"""
            MATCH (n {{tenantId: $t}})
            WHERE labels(n)[0] IN ['Task', 'Issue', 'ActionItem'] AND n.source IN $sources AND {VISIBLE}
              AND NOT toString(coalesce(n.m_completed, '0')) IN ['1', 'true', 'True']
              AND any(w IN $words WHERE toLower(coalesce(n.title, n.name, '')) CONTAINS w)
            RETURN {RETURN_HIT}
            ORDER BY {WHEN} DESC
            LIMIT $limit
        """
        rows = await self._run(
            cypher,
            {"t": tenant_id, "me": user_id, "words": words, "sources": etl_sources, "limit": limit},
        )
        return [{**r, "method": "graph", "score": 1.0} for r in rows]

    async def gaprio_actions(self, *, tenant_id: str, user_id: str, limit: int = 5) -> list[dict[str, Any]]:
        """Recent changes Gaprio made for this member (ETL records each as a GaprioAction node)."""
        cypher = """
            MATCH (n:GaprioAction {tenantId: $t})
            WHERE n.ownerUserId = $me OR $me IN coalesce(n.viewerIds, [])
            RETURN n.title AS title, n.tool AS tool, n.status AS status, n.externalUrl AS url,
                   toString(coalesce(n.updatedAt, n.createdAt)) AS at
            ORDER BY coalesce(n.updatedAt, n.createdAt) DESC
            LIMIT $limit
        """
        return await self._run(cypher, {"t": tenant_id, "me": user_id, "limit": limit})


def _fair_by_source(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Take turns between apps so one busy app can't crowd the others out of a listing."""
    queues: dict[str, list[dict[str, Any]]] = {}
    for hit in hits:
        queues.setdefault(str(hit.get("source") or ""), []).append(hit)
    merged: list[dict[str, Any]] = []
    while any(queues.values()):
        for queue in queues.values():
            if queue:
                merged.append(queue.pop(0))
    return merged


def now_utc() -> datetime:
    return datetime.now(UTC)

"""Corsair live retrieval: read records as the member (gaprio-corsair/src/routes/retrieval.ts).

  POST /internal/v1/retrieval/:source/search    { query }            → records + access receipt
  POST /internal/v1/retrieval/:source/content   { pointer | file }   → record (+ bytes) + receipt

Every call carries the backend-signed `authorization_ref`, the request scope, the member's grant and
the remaining budget. Corsair checks them and acts with the member's own connection. The receipt it
returns is checked here: same tenant, member, request, grant and generation, short-lived.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.contracts.actor import Actor, ConnectorGrant
from app.core.budget import Budget
from app.core.clock import parse_time
from app.core.errors import SourceError

RETRIEVAL_PATH = "/internal/v1/retrieval"


@dataclass(frozen=True)
class NativeRecord:
    resource_type: str
    data: dict[str, Any]
    version: str | None = None


@dataclass(frozen=True)
class ContentResult:
    record: NativeRecord | None
    binary: bytes | None = None
    mime_type: str = ""
    version: str | None = None
    partial: bool = False


def _verify_receipt(raw: Any, actor: Actor, grant: ConnectorGrant) -> None:
    """The receipt must name exactly this request and grant, and be fresh and short-lived."""
    if not isinstance(raw, dict):
        raise SourceError("invalid_response", "no access receipt")
    expected = {
        "tenant_id": actor.tenant_id,
        "user_id": actor.user_id,
        "request_id": actor.request_id,
        "connector_id": grant.connector_id,
        "grant_id": grant.grant_id,
        "source_principal_id": grant.source_principal_id,
        "generation": grant.generation,
    }
    if any(str(raw.get(k)) != v for k, v in expected.items()):
        raise SourceError("denied_or_missing", "receipt does not match the request")
    authorized, expires = parse_time(raw.get("authorized_at")), parse_time(raw.get("expires_at"))
    now = datetime.now(UTC)
    if (
        authorized is None
        or expires is None
        or authorized > now + timedelta(seconds=5)
        or expires <= now
        or expires - authorized > timedelta(seconds=120)
    ):
        raise SourceError("denied_or_missing", "receipt expired")


def _record(value: Any) -> NativeRecord:
    if not isinstance(value, dict) or not isinstance(value.get("data"), dict):
        raise SourceError("invalid_response", "bad record")
    return NativeRecord(
        resource_type=str(value.get("resource_type") or ""),
        data=value["data"],
        version=str(value["version"]) if value.get("version") else None,
    )


def _bytes(value: Any) -> bytes:
    if not isinstance(value, str):
        raise SourceError("invalid_response", "bad bytes")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise SourceError("invalid_response", "bad bytes") from None


class CorsairRetrieval:
    def __init__(self, client: httpx.AsyncClient, base_url: str) -> None:
        self.http = client
        self.base = base_url.rstrip("/") + RETRIEVAL_PATH

    async def _post(
        self, source: str, operation: str, actor: Actor, budget: Budget, payload: dict[str, Any]
    ) -> tuple[dict[str, Any], ConnectorGrant]:
        grant = actor.grant(source)
        if grant is None:
            raise SourceError("denied_or_missing", f"{source} is not connected")
        budget.call()
        remaining = budget.remaining()
        body = {
            "authorization_ref": actor.authorization_ref.get_secret_value(),
            "request": {
                "tenant_id": actor.tenant_id,
                "user_id": actor.user_id,
                "request_id": actor.request_id,
            },
            "grant": grant.model_dump(),
            "budget": {
                "remaining_ms": int(remaining * 1000),
                "max_bytes": max(1, budget.max_bytes - budget.bytes),
            },
            **payload,
        }
        try:
            res = await self.http.post(f"{self.base}/{source}/{operation}", json=body, timeout=remaining)
        except httpx.TimeoutException:
            raise SourceError("budget_exceeded", "timed out") from None
        except httpx.HTTPError as exc:
            raise SourceError("unavailable", type(exc).__name__) from None
        if res.status_code != 200:
            code = "unavailable"
            try:
                code = str(res.json().get("code") or code)
            except ValueError:
                pass
            raise SourceError(code if code in SourceError.CODES else "unavailable", f"{source} {operation}")
        try:
            data = res.json()
        except ValueError:
            raise SourceError("invalid_response", "not json") from None
        if not isinstance(data, dict):
            raise SourceError("invalid_response", "not an object")
        _verify_receipt(data.get("access"), actor, grant)
        return data, grant

    async def search(self, source: str, actor: Actor, query: str, budget: Budget) -> tuple[list[NativeRecord], bool]:
        """Native app search as the member → (records, incomplete). Drive returns `files`."""
        data, _ = await self._post(source, "search", actor, budget, {"query": query[:1000]})
        if source == "google_drive":
            files = data.get("files")
            if not isinstance(files, list):
                raise SourceError("invalid_response", "no files")
            records = [NativeRecord("file", f, str(f.get("version")) if f.get("version") else None) for f in files if isinstance(f, dict)]
        else:
            raw = data.get("records")
            if not isinstance(raw, list):
                raise SourceError("invalid_response", "no records")
            records = [_record(r) for r in raw]
        return records, bool(data.get("incomplete"))

    async def content(self, source: str, actor: Actor, resource_type: str, external_id: str, budget: Budget) -> ContentResult:
        """Read one record live, as the member."""
        if source == "google_drive":
            data, _ = await self._post(source, "content", actor, budget, {"file": {"id": external_id}})
            content = _bytes(data.get("content_b64"))
            budget.charge_bytes(len(content))
            return ContentResult(
                record=None,
                binary=content,
                mime_type=str(data.get("mime_type") or ""),
                version=str(data.get("version") or "") or None,
            )
        data, _ = await self._post(
            source,
            "content",
            actor,
            budget,
            {"pointer": {"resource_type": resource_type, "external_id": external_id}},
        )
        binary = _bytes(data["binary_b64"]) if data.get("binary_b64") is not None else None
        if binary is not None:
            budget.charge_bytes(len(binary))
        record = _record(data.get("record"))
        return ContentResult(record=record, binary=binary, version=record.version, partial=bool(data.get("partial")))

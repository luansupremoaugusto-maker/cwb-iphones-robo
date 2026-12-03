"""Export one fresh, read-only inventory snapshot into a private Google Sheet."""

from __future__ import annotations

import asyncio
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx
from google.auth import load_credentials_from_file
from google.auth.transport.requests import Request
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings

from app.adapters.catalog_cache import StoreCatalogCache
from app.adapters.mercado_phone import MercadoPhoneClient
from app.admin import (
    CATALOG_EXPORT_COLUMNS,
    CATALOG_SECTION_LABELS,
    _catalog_export_row,
    public_catalog_payload,
)
from app.config import get_settings

READY_SECTIONS = ("seminovos", "lacrados_pronta_entrega")
WRITE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"


class ExportSettings(BaseSettings):
    stories_export_spreadsheet_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,256}$")
    stories_export_tab_id: int = Field(ge=0)
    stories_export_google_credentials_file: SecretStr


def snapshot_rows(result: dict[str, Any], generated_at: datetime) -> list[list[str]]:
    payload = public_catalog_payload(result, None, None, generated_at.astimezone(timezone.utc).isoformat())
    records: list[list[str]] = []
    for section in READY_SECTIONS:
        for item in payload[section]:
            if item["disponibilidade"] != "Em estoque":
                continue
            row = _catalog_export_row(CATALOG_SECTION_LABELS[section], item)
            records.append([str(row[key]) for key in CATALOG_EXPORT_COLUMNS])
    return [
        ["Atualizado em (UTC)", payload["generated_at"], "Itens", str(len(records))],
        list(CATALOG_EXPORT_COLUMNS),
        *records,
    ]


def sheets_update(rows: list[list[str]], tab_id: int) -> dict[str, Any]:
    # Range (rather than start) clears prior user-entered values not covered
    # by the supplied rows in the same request; formatting stays untouched.
    return {"requests": [{"updateCells": {
        "range": {
            "sheetId": tab_id, "startRowIndex": 0,
            "startColumnIndex": 0, "endColumnIndex": len(CATALOG_EXPORT_COLUMNS),
        },
        "fields": "userEnteredValue",
        "rows": [
            {"values": [{"userEnteredValue": {"stringValue": value}} for value in row]}
            for row in rows
        ],
    }}]}


def access_token(path: str) -> str:
    credentials, _ = load_credentials_from_file(path, scopes=[WRITE_SCOPE])
    credentials.refresh(Request())
    if not credentials.token:
        raise RuntimeError("Google não retornou o token de escrita")
    return credentials.token


async def write_snapshot(
    client: httpx.AsyncClient, spreadsheet_id: str, token: str, payload: dict[str, Any],
) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", spreadsheet_id):
        raise ValueError("Identificador inválido para a planilha")
    response = await client.post(
        f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}:batchUpdate",
        headers={"Authorization": f"Bearer {token}"},
        json=payload,
    )
    if not response.is_success:
        raise RuntimeError(f"Google Sheets recusou a atualização (HTTP {response.status_code})")


async def export_once(config: ExportSettings) -> int:
    settings = get_settings()
    if not settings.mercado_phone_api_key:
        raise RuntimeError("A fonte de estoque não está configurada")
    token = await asyncio.to_thread(access_token, config.stories_export_google_credentials_file.get_secret_value())
    mercado = MercadoPhoneClient(settings)
    try:
        with TemporaryDirectory(prefix="stories-stock-") as directory:
            # No historical snapshot, wholesale/on-order source, external
            # photo hydration, database access or messaging integration.
            cache = StoreCatalogCache(mercado, settings, cache_path=Path(directory) / "stock.json")
            inventory = await cache.list_available_products()
        rows = snapshot_rows(inventory, datetime.fromtimestamp(cache.last_refresh, timezone.utc))
    finally:
        await mercado.aclose()

    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5), follow_redirects=False) as client:
        await write_snapshot(
            client, config.stories_export_spreadsheet_id, token,
            sheets_update(rows, config.stories_export_tab_id),
        )
    return len(rows) - 2


def main() -> int:
    try:
        config = ExportSettings()
        total = asyncio.run(export_once(config))
    except Exception as exc:
        # Remote payloads and configuration values are not safe cron logs.
        print(f"Exportação não concluída: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"Exportação de pronta entrega concluída: {total} item(ns)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

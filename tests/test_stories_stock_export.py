from datetime import datetime, timezone

import httpx
import pytest

from app.stories_stock_export import snapshot_rows, sheets_update, write_snapshot


NOW = datetime(2026, 12, 4, 0, 55, tzinfo=timezone.utc)


def test_exports_only_ready_rows_and_keeps_distinct_units():
    phone = {"nome": "iPhone 16", "capacidade": "128 GB", "cor": "Rosa",
             "quantidade": 1, "precos_brl": [3850], "saude_bateria": 90,
             "condicao": "seminovo", "serial": "secret", "imei": "hidden"}
    rows = snapshot_rows({
        "seminovos": [phone, {**phone, "saude_bateria": 88}, {**phone, "quantidade": 0}],
        "lacrados_pronta_entrega": [{**phone, "nome": "AirPods Pro 3", "condicao": "lacrado"}],
        "lacrados": [{**phone, "nome": "Somente encomenda"}],
    }, NOW)
    assert rows[0] == ["Atualizado em (UTC)", "2026-12-04T00:55:00+00:00", "Itens", "3"]
    assert [row[1] for row in rows[2:]] == ["iPhone 16", "iPhone 16", "AirPods Pro 3"]
    assert [row[7] for row in rows[2:4]] == ["90%", "88%"]
    assert rows[2][5] == "R$ 3.850,00"
    assert all(word not in repr(rows) for word in ("serial", "secret", "hidden", "Somente encomenda"))


def test_atomic_update_writes_literal_text_and_clears_trailing_stock():
    rows = snapshot_rows({"seminovos": [{"nome": "=1+1", "quantidade": 1}]}, NOW)
    data = sheets_update(rows, 812)["requests"][0]["updateCells"]
    assert data["range"] == {"sheetId": 812, "startRowIndex": 0, "startColumnIndex": 0, "endColumnIndex": len(rows[1])}
    assert data["fields"] == "userEnteredValue"
    assert data["rows"][2]["values"][1] == {"userEnteredValue": {"stringValue": "=1+1"}}
    empty = snapshot_rows({}, NOW)
    assert empty[0][-1] == "0" and len(empty) == 2


@pytest.mark.asyncio
async def test_rejected_google_write_does_not_claim_success_or_leak_token():
    def reject(req):
        assert req.headers["Authorization"] == "Bearer secret"
        assert req.url.path == "/v4/spreadsheets/book-id:batchUpdate"
        return httpx.Response(403, text="secret")

    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        with pytest.raises(RuntimeError, match="403") as error:
            await write_snapshot(client, "book-id", "secret", sheets_update(snapshot_rows({}, NOW), 0))
    assert "secret" not in str(error.value)


@pytest.mark.asyncio
async def test_failed_stock_read_never_overwrites_the_destination(monkeypatch):
    from types import SimpleNamespace

    from app import stories_stock_export as module

    async def unavailable(self):
        raise RuntimeError("fonte indisponível")

    async def no_write(*args, **kwargs):
        pytest.fail("a exportação não deveria publicar com a origem indisponível")

    monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(
        mercado_phone_api_key="example", mercado_phone_base_url="https://example.invalid",
    ))
    monkeypatch.setattr(module, "access_token", lambda path: "example")
    monkeypatch.setattr(module.MercadoPhoneClient, "fetch_all_inventory", unavailable)
    monkeypatch.setattr(module, "write_snapshot", no_write)
    with pytest.raises(RuntimeError, match="fonte indisponível"):
        await module.export_once(module.ExportSettings(
            stories_export_spreadsheet_id="book",
            stories_export_tab_id=0,
            stories_export_google_credentials_file="example.json",
        ))

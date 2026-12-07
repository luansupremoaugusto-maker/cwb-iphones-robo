from __future__ import annotations

from app.adapters.catalog_cache import StoreCatalogCache
from app.admin import public_catalog_payload
from app.agent import _format_available_products, _format_product_availability
from app.schemas import InventoryItem


def phone(name: str, *, item_id: str | None = None) -> InventoryItem:
    return InventoryItem(
        external_id=item_id or name,
        name=name,
        category="Celular",
        condition="seminovo",
        capacity="128 GB",
        price_brl=3000.0,
        quantity=1,
        availability="Disponível",
        color="Preto",
        search_text=f"{name} 128 gb celular seminovo",
        source="mercado_phone",
    )


def test_customer_availability_reply_places_e_iphone_models_before_base_models():
    items = [
        phone("iPhone 16"),
        phone("iPhone 17"),
        phone("iPhone 16 E"),
        phone("iPhone 17 E"),
    ]

    reply = _format_product_availability(items)
    listed_models = [
        line.split(" — ", 1)[0][2:]
        for line in reply.splitlines()
        if line.startswith("• iPhone ")
    ]

    assert listed_models == ["iPhone 16 E", "iPhone 16", "iPhone 17 E", "iPhone 17"]


def test_admin_catalog_and_full_list_place_e_models_before_base_models():
    items = [
        phone("iPhone 16"),
        phone("iPhone 17"),
        phone("iPhone 16 E"),
        phone("iPhone 17 E"),
    ]

    entries = StoreCatalogCache._individualize(items, sealed=False)
    admin_payload = public_catalog_payload(
        {"seminovos": entries}, None, None, "2026-09-29T12:00:00Z"
    )
    expected = ["iPhone 16 E", "iPhone 16", "iPhone 17 E", "iPhone 17"]
    assert [entry["nome"] for entry in admin_payload["seminovos"]] == expected

    reply = _format_available_products(admin_payload)
    listed_models = [line for line in reply.splitlines() if line in expected]
    assert listed_models == expected



async def test_admin_preserves_iphone_order_from_bot_sheet_only():
    from types import SimpleNamespace

    from app.adapters.google_sheets import parse_catalog_rows
    from app.main import _admin_catalog_payload

    sheet_items = parse_catalog_rows([
        ["Modelo", "Capacidade", "Cores", "Preço"],
        ["iPhone Duo", "512 GB", "Branco", "16100"],
        ["iPhone Duo", "256 GB", "Preto", "14900"],
        ["iPhone 18 Pro", "256 GB", "Bordô", "8700"],
        ["iPad 11", "128 GB", "Rosa", "3500"],
        ["iPhone 18 Pro Max", "256 GB", "Bordô", "9500"],
        ["iPhone Air", "256 GB", "Preto", "5900"],
        ["iPhone 17", "256 GB", "Branco", "6400"],
        ["iPhone 17E", "256 GB", "Preto", "4700"],
        ["iPhone 16", "128 GB", "Preto", "5000"],
        ["AirPods 5", "-", "-", "1300"],
    ])
    sheets = SimpleNamespace(items=sheet_items, last_refresh=None)
    cache = StoreCatalogCache.__new__(StoreCatalogCache)
    cache.sealed_cache = sheets
    cache.items = [phone("iPhone 17"), phone("iPhone 16")]
    cache._attach_photos = lambda item: item

    async def noop():
        pass

    async def keep_photos(items):
        return items

    cache.ensure_fresh = noop
    cache._attach_catalog_photos = keep_photos
    panel = await _admin_catalog_payload(SimpleNamespace(cache=cache, google_sheets=sheets))
    regular = await cache.list_available_products()

    def entries(payload):
        return [(row["nome"], row["capacidade"]) for row in payload["lacrados"]]

    assert [row for row in entries(panel) if row[0].startswith("iPhone")] == [
        (i.name, i.capacity) for i in sheet_items if i.name.startswith("iPhone")
    ]
    assert [row for row in entries(panel) if not row[0].startswith("iPhone")] == [
        row for row in entries(regular) if not row[0].startswith("iPhone")
    ]
    assert entries(regular) != entries(panel)
    assert [row["nome"] for row in panel["seminovos"]] == [
        row["nome"] for row in regular["seminovos"]
    ]

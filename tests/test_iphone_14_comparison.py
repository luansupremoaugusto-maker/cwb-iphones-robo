from __future__ import annotations

import time

from app.adapters.catalog_cache import StoreCatalogCache
from app.agent import AgentService
from app.config import Settings
from app.faq import FAQStore
from app.schemas import InventoryItem


class _UnusedInventoryClient:
    async def fetch_all_inventory(self):
        return []


async def test_reversed_model_comparison_and_plural_installment_followup(tmp_path):
    settings = Settings(
        google_sheets_enabled=False,
        mercado_cache_ttl_seconds=60,
        faq_path=str(tmp_path / "faq.yaml"),
    )
    cache = StoreCatalogCache(
        _UnusedInventoryClient(), settings, cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id=reference,
            name=model,
            category="Celular",
            capacity=capacity,
            color="Meia Noite",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=price,
            battery_health=battery,
            search_text=f"{model} {capacity} meia noite celular seminovo",
        )
        for reference, model, capacity, price, battery in (
            ("base", "iPhone 14", "128 GB", 1900, 90),
            ("plus-128", "iPhone 14 Plus", "128 GB", 2250, 95),
            ("plus-256", "iPhone 14 Plus", "256 GB", 2200, 81),
            ("plus-512", "iPhone 14 Plus", "512 GB", 2460, 95),
            ("pro", "iPhone 14 Pro", "128 GB", 2700, 91),
        )
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    comparison = "Fiquei interessada no iphone plus 14 , e o 14 normal."

    availability = await agent.respond(comparison)

    assert set(availability.product_references) == {"base", "plus-128", "plus-256", "plus-512"}
    assert "iPhone 14 Pro" not in availability.reply

    payment = await agent.respond(
        "Gostaria de saber o valor deles em 10 x no cartão",
        history=[
            {"role": "user", "content": comparison},
            {"role": "assistant", "content": availability.reply},
        ],
    )
    assert payment.reply.count("10x de R$") == 4
    assert payment.reply.count("\n1x de R$") == 4
    assert payment.reply.count("18x de R$") == 4
    assert "iPhone 14 Pro" not in payment.reply
    assert "R$ 1.900,00" in payment.reply
    assert "R$ 2.250,00" in payment.reply
    assert "R$ 2.200,00" in payment.reply
    assert "R$ 2.460,00" in payment.reply

    selected = "Iphone 14plus 128gb"
    selected_stock = await agent.respond(selected)
    selected_payment = await agent.respond(
        "Parcelado\nDe 10X",
        history=[
            {"role": "user", "content": comparison},
            {"role": "assistant", "content": availability.reply},
            {"role": "user", "content": "Gostaria de saber o valor deles em 10 x no cartão"},
            {"role": "assistant", "content": payment.reply},
            {"role": "user", "content": selected},
            {"role": "assistant", "content": selected_stock.reply},
        ],
    )
    assert "10x de R$ 256,85" in selected_payment.reply
    assert "18x de R$" in selected_payment.reply
    assert "512GB" not in selected_payment.reply

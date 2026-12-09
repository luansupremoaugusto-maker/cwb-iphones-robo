from __future__ import annotations

import time

import pytest

from app.adapters.catalog_cache import StoreCatalogCache
from app.adapters.mercado_phone import InventoryCache
from app.agent import AgentService
from app.config import Settings
from app.faq import FAQStore
from app.schemas import InventoryItem


class EmptyMercadoClient:
    async def fetch_all_inventory(self):
        return []


def build_empty_agent(tmp_path):
    settings = Settings(faq_path="data/faq.yaml")
    cache = InventoryCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    return AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)


class SealedRateCatalog:
    def __init__(self):
        self.items = [
            InventoryItem(
                external_id="sheet:iphone-17-pro-256",
                name="iPhone 17 Pro",
                category="Novo lacrado",
                capacity="256 GB",
                price_brl=4000.0,
                condition="novo lacrado",
                source="google_sheets",
                search_text="iphone 17 pro 256 gb novo lacrado",
            )
        ]

    async def search(self, query: str, limit: int = 5):
        return self.items[:limit]

    async def get(self, product_id: str):
        return next((item for item in self.items if item.external_id == product_id), None)


def build_rate_agent(tmp_path):
    settings = Settings(
        google_sheets_enabled=True,
        mercado_cache_ttl_seconds=60,
        faq_path="data/faq.yaml",
    )
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=SealedRateCatalog(),
    )
    cache.last_refresh = time.time()
    return AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)


@pytest.mark.asyncio
async def test_watch_price_list_and_color_with_installment_interest(tmp_path):
    agent = build_rate_agent(tmp_path)
    agent.cache.sealed_cache.items = [
        InventoryItem(
            external_id=f"sheet:watch-se3-{size}",
            name="Apple Watch SE 3",
            category="Apple Watch",
            capacity=f"{size} mm",
            color=color,
            price_brl=price,
            condition="novo lacrado",
            source="google_sheets",
            search_text=f"apple watch se 3 {size}mm {color} novo lacrado",
        )
        for size, color, price in [(40, "Estelar", 2000), (44, "Meia-noite", 2200)]
    ]
    question = "gostaria de ver os preços dos apple watchs?"
    listing = await agent.respond(question)
    assert "R$ 2.200,00" in listing.reply
    assert "por encomenda" in listing.reply.lower()

    for offer in (
        listing.reply,
        "Apple Watch disponíveis\n**Novos lacrados**\n"
        "• Series 12 46 mm — R$ 3.400\n• SE 3 44 mm — R$ 2.200\n"
        "• SE 3 40 mm — R$ 2.000\n• Ultra 2 49 mm — R$ 3.630",
    ):
        decision = await agent.respond(
            "o se de 44 é que cor? e parcelado fica  quanto de juros?",
            history=[
                {"role": "user", "content": question},
                {"role": "assistant", "content": offer},
            ],
        )
        assert not decision.handoff
        assert "Apple Watch SE 3 44 mm" in decision.reply
        assert "Meia-noite" in decision.reply
        assert "Estelar" not in decision.reply
        assert "Preço à vista: R$ 2.200,00" in decision.reply
        assert "juros da máquina" in decision.reply
        assert all(f"\n{count}x de " in decision.reply for count in range(1, 19))
        assert "Qual modelo" not in decision.reply

    agent.cache.sealed_cache.items.pop()
    agent.cache.items = [
        InventoryItem(
            external_id="used-watch", name="Apple Watch SE 3", category="Apple Watch",
            capacity="44 mm", color="Prateado", condition="seminovo",
            availability="Disponível para venda", quantity=1, price_brl=1800,
            search_text="apple watch se 3 44mm prateado seminovo",
        )
    ]
    unavailable = await agent.respond(
        "Apple Watch SE 3 44 mm lacrado é que cor? E em 12x quanto de juros?",
    )
    assert "Não consegui confirmar as cores e o preço atual do Apple Watch SE 3 44 mm" in unavailable.reply
    assert "Estelar" not in unavailable.reply
    assert "Prateado" not in unavailable.reply
    assert "18x de" not in unavailable.reply


@pytest.mark.asyncio
async def test_no_interest_installment_followup_explains_machine_fee(tmp_path):
    agent = build_empty_agent(tmp_path)

    first = await agent.respond("nao tem sem juros?")
    followup = await agent.respond(
        "quero saber se é possível parcelar sem juros.",
        history=[
            {"role": "user", "content": "nao tem sem juros?"},
            {"role": "assistant", "content": first.reply},
        ],
    )

    for decision in (first, followup):
        reply = decision.reply.lower()
        assert decision.handoff is False
        assert "não há parcelamento sem juros" in reply
        assert "juros da máquina" in reply
        assert "valor passado no cartão" in reply
        assert "quantidade de parcelas" in reply
        assert "qual modelo" not in reply
        assert "%" not in decision.reply


@pytest.mark.asyncio
async def test_generic_rate_question_avoids_percentage_disclosure_and_asks_model(tmp_path):
    agent = build_empty_agent(tmp_path)

    decision = await agent.respond("Mas possuem a taxa?")

    reply = decision.reply.lower()
    assert decision.handoff is False
    assert "cart\u00e3o de cr\u00e9dito" in reply
    assert "m\u00e1quina f\u00edsica" in reply
    assert "%" not in decision.reply
    assert "4,95%" not in decision.reply
    assert "19,20%" not in decision.reply
    assert "qual modelo e capacidade voc\u00ea gostaria de simular" in reply
    assert "taxas do link" not in reply


@pytest.mark.asyncio
async def test_rate_question_after_multi_unit_offer_simulates_selected_color(tmp_path):
    agent = build_rate_agent(tmp_path)
    agent.cache.items = [
        InventoryItem(
            external_id="iphone-13-midnight-93",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            color="MEIA-NOITE",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=1810.0,
            battery_health=93,
            search_text="iphone 13 meia-noite 128 gb celular seminovo bateria 93",
        ),
        InventoryItem(
            external_id="iphone-13-midnight-91",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            color="MEIA-NOITE",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=1760.0,
            battery_health=91,
            search_text="iphone 13 meia-noite 128 gb celular seminovo bateria 91",
        ),
        InventoryItem(
            external_id="iphone-13-blue-82",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            color="AZUL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=1660.0,
            battery_health=82,
            search_text="iphone 13 azul 128 gb celular seminovo bateria 82",
        ),
    ]
    agent.cache.sealed_cache.items = []

    decision = await agent.respond(
        "O azul parcela no cartão? Tem juros?",
        history=[
            {"role": "user", "content": "Qual valor e saúde da bateria"},
            {
                "role": "assistant",
                "content": "Claro! De qual modelo e capacidade você gostaria de saber o valor e a saúde da bateria?",
            },
            {"role": "user", "content": "Do 13"},
            {
                "role": "assistant",
                "content": (
                    "Do iPhone 13 seminovo, encontrei estas opções:\n"
                    "• 128GB, meia-noite — R$ 1.810, bateria 93%\n"
                    "• 128GB, meia-noite — R$ 1.760, bateria 91%\n"
                    "• 128GB, azul — R$ 1.660, bateria 82%"
                ),
            },
        ],
    )

    reply = decision.reply.lower()
    assert decision.handoff is False
    assert "iPhone 13, seminovo, azul" in decision.reply
    assert "Preço à vista: R$ 1.660,00" in decision.reply
    assert "18x de" in decision.reply
    assert "juros da máquina" not in reply
    assert "r$ 1.810,00" not in reply
    assert "r$ 1.760,00" not in reply
    assert "qual modelo e capacidade" not in reply


@pytest.mark.asyncio
async def test_rate_followup_confirms_previous_installment_table_includes_interest(tmp_path):
    agent = build_empty_agent(tmp_path)
    history = [
        {
            "role": "user",
            "content": "eu queria na faixa de preço de 3000 no máximo em 18x",
        },
        {
            "role": "assistant",
            "content": (
                "Parcelamento do IPHONE 14 PRO 256GB\n"
                "Preço à vista: R$ 3.080,00\n"
                "1x de R$ 3.240,40 (total R$ 3.240,40)\n"
                "18x de R$ 211,77 (total R$ 3.811,88)\n\n"
                "Valores calculados para pagamento no cartão de crédito."
            ),
        },
    ]

    decision = await agent.respond("isso já com a taxa de juros?", history=history)

    reply = decision.reply.lower()
    assert decision.handoff is False
    assert reply.startswith("sim")
    assert "valores" in reply
    assert "já incluem" in reply
    assert "juros" in reply
    assert "qual modelo" not in reply
    assert "%" not in decision.reply


@pytest.mark.asyncio
async def test_generic_installment_count_after_shipping_simulates_selected_model_not_random_products(tmp_path):
    agent = build_rate_agent(tmp_path)
    agent.cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:iphone-16-pro-max-256",
            name="iPhone 16 Pro Max",
            capacity="256 GB",
            price_brl=7600.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 16 pro max prateado 256 gb novo lacrado",
        ),
        InventoryItem(
            external_id="sheet:watch-11-46",
            name="Apple Watch Series 11",
            category="Apple Watch",
            capacity="46MM",
            price_brl=2600.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="apple watch series 11 46mm novo lacrado",
        ),
        InventoryItem(
            external_id="sheet:watch-11-42",
            name="Apple Watch Series 11",
            category="Apple Watch",
            capacity="42MM",
            price_brl=2400.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="apple watch series 11 42mm novo lacrado",
        ),
        InventoryItem(
            external_id="sheet:iphone-17-air-256",
            name="iPhone 17 Air",
            capacity="256 GB",
            price_brl=5500.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 17 air 256 gb novo lacrado",
        ),
    ]
    history = [
        {"role": "user", "content": "iPhone 16 Pro Max 91 de bateria"},
        {
            "role": "assistant",
            "content": (
                "iPhone 16 Pro Max — Prateado — 256 GB — NOVO LACRADO — R$ 7.600,00. "
                "Os lacrados são por encomenda, com prazo de 1 semana."
            ),
        },
        {"role": "user", "content": "Vocês entregam"},
        {
            "role": "assistant",
            "content": (
                "Enviamos para Curitiba e região por motoboy. Para fora de Curitiba, "
                "enviamos por Sedex. O pagamento deve ser antecipado antes do despacho."
            ),
        },
    ]

    decision = await agent.respond("Vocês parcelam em quantas vezes", history=history)

    reply = decision.reply.lower()
    assert decision.handoff is False
    assert decision.product_references == []
    assert "parcelamento do iphone 16 pro max 256 gb" in reply
    assert "preço à vista: r$ 7.600,00" in reply
    assert "1x de" in decision.reply
    assert "18x de" in decision.reply
    assert "apple watch" not in reply
    assert "iphone 17 air" not in reply


@pytest.mark.asyncio
async def test_rate_prompt_followup_calculates_model_without_handoff(tmp_path):
    agent = build_rate_agent(tmp_path)
    initial = await agent.respond("Mas possuem a taxa?")

    decision = await agent.respond(
        "iPhone 17 Pro 256 GB",
        history=[
            {"role": "user", "content": "Mas possuem a taxa?"},
            {"role": "assistant", "content": initial.reply},
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPhone 17 Pro 256 GB" in decision.reply
    assert "1x de" in decision.reply
    assert "18x de" in decision.reply
    assert "atendente" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_advancing_card_installments_depends_on_the_issuer(tmp_path):
    agent = build_rate_agent(tmp_path)
    history = [
        {"role": "user", "content": "Quanto fica em 10x no cartão?"},
        {
            "role": "assistant",
            "content": (
                "Parcelamento do IPHONE 14 PLUS 128GB\n"
                "10x de R$ 256,85 (total R$ 2.568,49)\n"
                "Valores calculados para pagamento no cartão de crédito."
            ),
        },
    ]

    decision = await agent.respond("Se adiantar as parcelas os juros cai?", history=history)

    assert "emissor do cartão" in decision.reply
    assert "confira no app" in decision.reply
    assert not decision.handoff

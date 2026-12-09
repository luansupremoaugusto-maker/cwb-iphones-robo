from __future__ import annotations

import pytest

from app.adapters.catalog_cache import StoreCatalogCache
from app.adapters.mercado_phone import InventoryItem
from app.agent import AgentService
from app.config import Settings
from app.faq import FAQStore


class EmptyInventory:
    async def fetch_all_inventory(self):
        return []


def agent_for(tmp_path):
    settings = Settings(_env_file=None, faq_path="data/faq.yaml")
    return AgentService(
        StoreCatalogCache(EmptyInventory(), settings, cache_path=tmp_path / "stock.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )


def quote(offers: str):
    return [
        {"role": "user", "content": "Tem iPhone 14 Pro 128 GB ou 256 GB?"},
        {"role": "assistant", "content": offers},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("condition,quoted,expected", [
    ("SEMINOVO", False, "cabo e fonte"),
    ("SEMINOVO", True, "apenas o cabo original"),
    ("LACRADO", False, "apenas o cabo original"),
])
async def test_accessory_question_uses_device_condition(tmp_path, condition, quoted, expected):
    agent = agent_for(tmp_path)

    async def fetch_inventory():
        return [InventoryItem(
            external_id="iphone-in-stock", name="iPhone 15 Pro Max", category="Celular",
            capacity="256", condition=condition, availability="Disponível para venda",
            quantity=1, price_brl=4000, search_text=f"iPhone 15 Pro Max {condition}",
        )]

    agent.cache.client.fetch_all_inventory = fetch_inventory
    history = [{"role": "assistant", "content": "iPhone 15 Pro Max lacrado 256 GB por R$ 5.000,00"}]
    response = await agent.respond(
        "O iPhone 15 Pro Max 256 GB vem com carregador novo?", history if quoted else None,
    )

    assert expected in response.reply
    assert ("sem estoque" in response.reply) == quoted
    assert "prazo" not in response.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("sep", [" ", "\n"])
@pytest.mark.parametrize("stock_model", ["IPHONE 15 PRO", "IPHONE 15 PRO MAX"])
async def test_grouped_accessory_question_checks_exact_iphone_stock(tmp_path, sep, stock_model):
    agent = agent_for(tmp_path)

    async def fetch_inventory():
        return [
            InventoryItem(
                external_id="iphone-in-stock",
                name=stock_model,
                category="Celular",
                capacity="256GB",
                condition="SEMINOVO",
                availability="Disponível para venda",
                quantity=1,
                price_brl=4000,
                search_text=f"{stock_model} seminovo",
            )
        ]

    agent.cache.client.fetch_all_inventory = fetch_inventory
    response = await agent.respond(
        sep.join([
            "Oi", "O iphone 15 pro max vem com carregador",
            "Película capinha?", "Sabe me dizer oq vem junto?",
        ])
    )

    if stock_model == "IPHONE 15 PRO":
        assert "iPhone 15 Pro Max está sem estoque" in response.reply
    else:
        assert "sem estoque" not in response.reply
        assert "cabo original" not in response.reply
    assert "cabo e fonte" in response.reply
    assert "película" in response.reply and "R$ 10,00" in response.reply
    assert not response.handoff
    assert not response.product_references and not response.image_urls


@pytest.mark.asyncio
@pytest.mark.parametrize("sep", [" ", "\n"])
async def test_answers_condition_warranty_charger_case_and_installments(tmp_path, sep):
    agent = agent_for(tmp_path)
    question = sep.join([
        "Como estão as condições do aparelho?",
        "Qual o prazo de garantia?",
        "Tem carregador e capinha de brinde?",
        "Parcela?",
    ])
    response = await agent.respond(question, history=quote(
        "iPhone 14 Pro 128 GB seminovo por R$ 2.900,00. "
        "iPhone 14 Pro 256 GB seminovo por R$ 3.050,00."
    ))
    reply = response.reply.lower()
    assert "seminovo" in reply
    assert "90 dias" in reply
    assert "1 ano" not in reply
    assert "cabo e fonte" in reply
    assert "capinha não é brinde" in reply
    assert "r$ 10,00" in reply
    assert "cartão de crédito" in reply and ("18x" in reply or "18 vezes" in reply)
    assert "atendente" in reply and response.handoff
    assert "sem marcas" not in reply


@pytest.mark.asyncio
async def test_charger_and_gift_respect_sealed_condition_and_no_handoff(tmp_path):
    response = await agent_for(tmp_path).respond(
        "Tem fonte e capinha de brinde? Qual a garantia? Vocês parcelam?",
        history=quote("iPhone 14 Pro lacrado por R$ 3.900,00."),
    )
    reply = response.reply.lower()
    assert "1 ano" in reply and "apple" in reply
    assert "90 dias" not in reply
    assert "cabo original" in reply and "sem fonte" in reply
    assert "capinha não é brinde" in reply
    assert "cartão de crédito" in reply and ("18x" in reply or "18 vezes" in reply)
    assert not response.handoff


@pytest.mark.asyncio
async def test_mixed_quote_does_not_inherit_condition_from_older_offer(tmp_path):
    history = [
        *quote("iPhone 14 Pro seminovo por R$ 2.900,00."),
        *quote("iPhone 14 Pro seminovo R$ 2.900,00 e novo lacrado R$ 3.900,00."),
    ]
    response = await agent_for(tmp_path).respond(
        "Quanto tempo de garantia? Tem carregador? Parcela?", history=history,
    )
    reply = response.reply.lower()
    assert "90 dias" in reply and "1 ano" in reply
    assert "cabo e fonte" in reply and "cabo original" in reply
    assert "cartão de crédito" in reply
    assert not response.handoff


@pytest.mark.asyncio
async def test_explicit_whatsapp_quote_selects_the_used_offer(tmp_path):
    used = "iPhone 14 Pro 128 GB seminovo por R$ 2.900,00."
    history = [
        *quote(used),
        *quote("iPhone 14 Pro 256 GB lacrado por R$ 3.900,00."),
        {"role": "assistant", "content": used, "whatsapp_quote": "true"},
    ]
    response = await agent_for(tmp_path).respond(
        "Oi, boa tarde!\nQual a garantia? Tem carregador? Parcela? Obrigada!", history=history,
    )
    assert "90 dias" in response.reply and "cabo e fonte" in response.reply
    assert "1 ano" not in response.reply and "cartão de crédito" in response.reply
    assert not response.handoff


@pytest.mark.asyncio
async def test_keeps_interest_question_in_combined_reply(tmp_path):
    response = await agent_for(tmp_path).respond(
        "Tem carregador e capinha? Qual a garantia e os juros?",
        history=quote("iPhone 14 Pro 128 GB seminovo por R$ 2.900,00."),
    )
    reply = response.reply.lower()
    assert "cabo e fonte" in reply
    assert "capinhas" in reply
    assert "90 dias" in reply
    assert "taxa de juros" in reply


@pytest.mark.asyncio
@pytest.mark.parametrize("accessory", ["película", "protetor de câmera"])
async def test_combined_gift_question_answers_requested_accessory(tmp_path, accessory):
    response = await agent_for(tmp_path).respond(
        f"Tem carregador e {accessory} de brinde?",
        history=quote("iPhone 14 Pro 128 GB seminovo por R$ 2.900,00."),
    )
    reply = response.reply.lower()
    assert "cabo e fonte" in reply
    assert accessory.split()[0] in reply
    assert "separadamente por r$ 10,00" in reply


@pytest.mark.asyncio
@pytest.mark.parametrize("capacity", [" — 128 GB", ""])
@pytest.mark.parametrize(
    ("model", "warranty", "charger"),
    [
        ("13 Pro", "90 dias", "cabo e fonte"),
        ("15 Pro", "1 ano", "cabo original"),
    ],
)
async def test_combined_policies_use_condition_of_selected_model(tmp_path, capacity, model, warranty, charger):
    response = await agent_for(tmp_path).respond(
        f"Qual a garantia do iPhone {model}? Tem carregador?",
        history=quote(
            f"• iPhone 13 Pro{capacity} — SEMINOVO — R$ 2.200,00\n"
            f"• iPhone 15 Pro{capacity} — LACRADO — R$ 5.000,00"
        ),
    )
    reply = response.reply.lower()
    assert warranty in reply and charger in reply
    assert ("90 dias" in reply) != ("1 ano" in reply)
    assert ("cabo e fonte" in reply) != ("cabo original" in reply)


@pytest.mark.asyncio
async def test_selected_model_keeps_both_policies_when_one_offer_has_no_capacity(tmp_path):
    response = await agent_for(tmp_path).respond(
        "Qual a garantia do iPhone 14 Pro? Tem carregador?",
        history=quote(
            "• iPhone 14 Pro — 128 GB — SEMINOVO — R$ 2.900,00\n"
            "• iPhone 14 Pro — capacidade não informada — LACRADO — R$ 3.900,00"
        ),
    )
    reply = response.reply.lower()
    assert "90 dias" in reply and "1 ano" in reply
    assert "cabo e fonte" in reply and "cabo original" in reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "warranty", "charger"),
    [("13 Pro", "90 dias", "cabo e fonte"), ("15 Pro", "1 ano", "cabo original")],
)
async def test_selected_model_inherits_its_section_condition(tmp_path, model, warranty, charger):
    response = await agent_for(tmp_path).respond(
        f"Qual a garantia do iPhone {model}? Tem carregador?",
        history=quote(
            "Seminovos disponíveis:\n"
            "• iPhone 13 Pro — 128 GB — R$ 2.200,00\n"
            "Lacrados disponíveis:\n"
            "• iPhone 15 Pro — capacidade não informada — R$ 5.000,00"
        ),
    )
    reply = response.reply.lower()
    assert warranty in reply and charger in reply
    assert ("90 dias" in reply) != ("1 ano" in reply)
    assert ("cabo e fonte" in reply) != ("cabo original" in reply)

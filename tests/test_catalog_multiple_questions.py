from __future__ import annotations

import pytest

from app.adapters.catalog_cache import StoreCatalogCache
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

from datetime import datetime
from types import SimpleNamespace

import pytest

import app.agent as agent_module
from test_catalog_multiple_questions import InventoryItem, agent_for


@pytest.mark.asyncio
async def test_mixed_catalog_recess_and_warranty(tmp_path, monkeypatch):
    agent = agent_for(tmp_path)
    monkeypatch.setattr(agent_module, "_store_now", lambda: datetime(2026, 12, 27, 19))

    def inventory():
        return [
            InventoryItem(
                external_id=str(i), name=f"iPhone {model}", category="Celular",
                capacity="256", condition=condition, availability="Disponível para venda",
                quantity=1, price_brl=4000, search_text=f"iPhone {model} {condition}",
            )
            for i, (model, condition) in enumerate([
                (13, "SEMINOVO"), (14, "LACRADO"),
            ])
        ]

    used, sealed = inventory()
    agent.cache.sealed_cache = SimpleNamespace(items=[sealed])

    async def stock():
        return [used]

    agent.cache.client.fetch_all_inventory = stock
    question = "Quais iPhones vocês têm disponíveis?"
    catalog = await agent.respond(question)
    history = [
        {"role": "user", "content": question},
        {"role": "assistant", "content": catalog.reply},
    ]
    warranty = await agent.respond("Qual a garantia?", history=history)
    assert "90 dias" in warranty.reply and "1 ano" in warranty.reply, (warranty.reply, catalog.reply)
    assert "somente a partir de 04/01/2027 às 9h" in catalog.reply
    assert "pagamento deve ser antecipado" in catalog.reply
    monkeypatch.setattr(agent_module, "_store_now", lambda: datetime(2027, 1, 4, 9))
    reopened = await agent.respond(question)
    assert "com horário marcado e pagamento na hora" in reopened.reply
    assert "04/01" not in reopened.reply

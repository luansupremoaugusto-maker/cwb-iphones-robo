from __future__ import annotations

import time

import pytest

from app.adapters.catalog_cache import _requested_iphone_model_keys
from app.agent import _extract_budget_limit
from test_lacrado_alternatives import _seminovo_item, build_agent


ALANA_REQUEST = (
    "Poderia me informar o preço dos iPhones pro Max a partir do 13 pro Max até o 16"
)


@pytest.mark.parametrize(
    "request_text",
    (
        ALANA_REQUEST,
        "Preço dos iPhones Pro Max do 13 ao 16",
        "Preço do iPhone 13 até o iPhone 16 Pro Max",
        "Preço do iPhone 13 Pro Max até o iPhone 16 Pro Max",
    ),
)
def test_pro_max_range_is_bounded_and_not_a_budget(request_text):
    assert _requested_iphone_model_keys(request_text) == tuple(
        (number, "pro max") for number in range(13, 17)
    )
    assert _extract_budget_limit(request_text) is None


@pytest.mark.parametrize(
    ("request_text", "budget"),
    (
        (f"{ALANA_REQUEST}, e até R$ 4.600", 4600),
        ("iPhone 13 Pro Max até R$ 16", 16),
        ("iPhone 13 até 16 mil", 16000),
        ("iPhone 13 até 16,00", 16),
    ),
)
def test_model_range_keeps_actual_budget(request_text, budget):
    assert _extract_budget_limit(request_text) == budget


@pytest.mark.asyncio
@pytest.mark.parametrize("budget", ("", ", limite até R$ 4.550"))
async def test_range_quotes_include_each_eligible_pro_max_generation(tmp_path, budget):
    agent = build_agent(tmp_path)
    expected = {f"pro-max-{number}" for number in range(13, 16)}
    if not budget:
        expected.add("pro-max-16")
    agent.cache.items = [
        _seminovo_item(
            f"pro-max-{number}",
            f"iPhone {number} Pro Max",
            "256 GB",
            3000 + number * 100,
        )
        for number in range(12, 18)
    ] + [
        _seminovo_item("base-16", "iPhone 16", "256 GB", 4100),
        _seminovo_item("pro-15", "iPhone 15 Pro", "256 GB", 4200),
        _seminovo_item("sold-14", "iPhone 14 Pro Max", "256 GB", 4300).model_copy(
            update={"quantity": 0, "availability": "Vendido"}
        ),
    ]
    agent.cache.last_refresh = time.time()

    decision = await agent.respond(ALANA_REQUEST + budget)

    assert decision.handoff is False
    assert set(decision.product_references) == expected, decision.reply
    assert "R$ 16,00" not in decision.reply
    assert "R$ 4.300,00" in decision.reply
    assert "R$ 4.400,00" in decision.reply
    assert "R$ 4.500,00" in decision.reply
    assert ("R$ 4.600,00" in decision.reply) == (not budget)

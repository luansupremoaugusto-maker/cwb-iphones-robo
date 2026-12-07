from __future__ import annotations

import time

import pytest

from app.adapters.catalog_cache import (
    _closed_iphone_model_range,
    _normalize,
    _requested_iphone_model_keys,
)
from app.agent import _extract_budget_limit
from test_lacrado_alternatives import _seminovo_item, build_agent


@pytest.mark.parametrize(
    "request_text",
    (
        "Quero preços do 13 a 16",
        "Quais modelos do 13 até o 16?",
        "13 a 16",
        "Do 13 ao 16, até R$ 4.600",
    ),
)
def test_bare_generation_range_expands(request_text):
    assert _requested_iphone_model_keys(request_text) == tuple(
        (generation, "") for generation in range(13, 17)
    )


@pytest.mark.parametrize(
    ("request_text", "limit"),
    (
        ("Quais modelos do 13 até o 16?", None),
        ("Quais modelos do 13 até o 16, até R$ 4.600?", 4600),
        ("iPhone 13 até R$ 1.600", 1600),
        ("13 até 16 reais", 16),
        ("13 até 16 mil", 16000),
        ("13 até 16,00", 16),
        ("Preço de 13 até 16 parcelas", None),
        ("Chega do dia 13 até o 16/12?", None),
    ),
)
def test_bare_range_does_not_swallow_real_budgets(request_text, limit):
    assert _extract_budget_limit(request_text) == limit


@pytest.mark.parametrize(
    "request_text",
    (
        "Quero 13 a 16 unidades",
        "iPhones para entrega de 13 a 16 dias",
        "Chega do dia 13 até o 16/12?",
        "Recebo do 13 ao 16?",
        "R$ 13 até 16",
        "13 até 16%",
        "Quais Apple Watches do 13 até o 16?",
        "13 a 16 de dezembro",
        "13 até 16 de março",
    ),
)
def test_unrelated_numbers_are_not_iphone_ranges(request_text):
    assert _closed_iphone_model_range(_normalize(request_text)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("request_text", "expected"),
    (
        ("Quero preços do 13 a 16", {13, 14, 15, 16}),
        ("Quais modelos do 13 até o 16?", {13, 14, 15, 16}),
        ("13 a 16", {13, 14, 15, 16}),
        ("13 ao 16", {13, 14, 15, 16}),
        ("13 até 16", {13, 14, 15, 16}),
        ("13 a 16 de dezembro", set()),
        ("13 até 16 de dezembro", set()),
        ("Quais modelos do 13 até o 16, até R$ 2.500?", {13, 14, 15}),
    ),
)
async def test_unprefixed_generation_range_quotes_matching_stock(tmp_path, request_text, expected):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item(f"base-{generation}", f"iPhone {generation}", "128 GB", 1000 + generation * 100)
        for generation in range(12, 18)
    ] + [
        _seminovo_item("sold-14", "iPhone 14", "256 GB", 2200).model_copy(
            update={"quantity": 0, "availability": "Vendido"}
        )
    ]
    agent.cache.sealed_cache.items = []
    agent.cache.last_refresh = time.time()

    decision = await agent.respond(request_text)

    assert not decision.handoff
    assert set(decision.product_references) == {f"base-{generation}" for generation in expected}, decision.reply
    assert "R$ 16,00" not in decision.reply

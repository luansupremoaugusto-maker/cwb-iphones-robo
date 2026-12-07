import pytest

from test_product_model_guard import _sealed_item, build_agent


@pytest.mark.parametrize("include_17", [True, False])
async def test_common_storage_typo_keeps_both_sealed_price_requests(tmp_path, include_17):
    agent = build_agent(tmp_path)
    agent.cache.sealed_cache.items = [
        _sealed_item("18-256", "iPhone 18 Pro", "256 GB", 8400),
        _sealed_item("18-512", "iPhone 18 Pro", "512 GB", 9600),
        _sealed_item("unrelated", "iPhone 16", "256 GB", 4900),
    ]
    if include_17:
        agent.cache.sealed_cache.items.append(
            _sealed_item("17-256", "iPhone 17 Pro Max", "256 GB", 7900)
        )
    result = await agent.respond(
        "Q valor esta o iphone 17 pro max 265 gb?\nE o iphone 18 pro 265 gb?\nNovo"
    )
    expected = {"18-256"} | ({"17-256"} if include_17 else set())
    assert set(result.product_references) == expected
    assert "256 GB" in result.reply
    assert "iPhone 17 Pro Max" in result.reply
    assert ("Não localizei" in result.reply) is not include_17
    assert "Lista completa" not in result.reply
    assert "iPhone 16" not in result.reply
    assert result.handoff is False


async def test_storage_typo_with_no_exact_models_does_not_dump_full_catalog(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.sealed_cache.items = [
        _sealed_item("18-512", "iPhone 18 Pro", "512 GB", 9600),
        _sealed_item("unrelated", "iPhone 16", "256 GB", 4900),
    ]
    result = await agent.respond(
        "Q valor esta o iphone 17 pro max 265 gb?\nE o iphone 18 pro 265 gb?\nNovo"
    )
    assert not result.product_references
    assert "256 GB" in result.reply
    assert "iPhone 17 Pro Max" in result.reply and "iPhone 18 Pro" in result.reply
    assert "Lista completa" not in result.reply
    assert "iPhone 16" not in result.reply

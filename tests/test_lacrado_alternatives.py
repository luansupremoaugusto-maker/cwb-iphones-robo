from __future__ import annotations

import time

import pytest

from app.adapters.catalog_cache import StoreCatalogCache
from app.agent import (
    CATALOG_BUYER_DETAILS_REASON,
    CATALOG_BUYER_DETAILS_REPLY,
    AgentService,
    _normalize,
)
from app.config import Settings
from app.faq import FAQStore
from app.schemas import InventoryItem
from app.trade_in import TRADE_IN_FORM, is_trade_in_request


class EmptyMercadoClient:
    async def fetch_all_inventory(self):
        return []


def _sealed_item(item_id: str, name: str, capacity: str, price: float) -> InventoryItem:
    return InventoryItem(
        external_id=item_id,
        name=name,
        category="Novo lacrado",
        capacity=capacity,
        price_brl=price,
        source="google_sheets",
        condition="novo lacrado",
        availability="Preco confirmado",
        search_text=f"{name} {capacity} novo lacrado",
    )


def _seminovo_item(item_id: str, name: str, capacity: str, price: float) -> InventoryItem:
    return InventoryItem(
        external_id=item_id,
        name=name,
        category="Celular",
        capacity=capacity,
        color="ROSA",
        price_brl=price,
        source="mercado_phone",
        condition="seminovo",
        availability="Disponivel para venda",
        quantity=1,
        battery_health=88,
        search_text=f"{name} {capacity} rosa celular seminovo",
    )


def _ready_sealed_item(
    item_id: str,
    name: str,
    capacity: str,
    price: float,
    color: str = "AZUL-INTENSO",
) -> InventoryItem:
    return InventoryItem(
        external_id=item_id,
        name=name,
        category="Celular",
        capacity=capacity,
        color=color,
        price_brl=price,
        source="mercado_phone",
        condition="LACRADO",
        availability="Disponível para venda",
        quantity=1,
        search_text=f"{name} {capacity} {color} celular lacrado",
    )


class SealedCatalog:
    def __init__(self):
        self.items = [_sealed_item("iphone-16-lacrado", "iPhone 16", "128 GB", 4600)]

    async def ensure_fresh(self):
        return None

    async def search(self, query: str, limit: int = 5):
        return self.items[:limit]

    async def get(self, product_id: str):
        return next((item for item in self.items if item.external_id == product_id), None)


def build_agent(tmp_path):
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=SealedCatalog(),
    )
    cache.items = [_seminovo_item("iphone-15-plus-rosa", "iPhone 15 Plus", "128 GB", 2830)]
    cache.last_refresh = time.time()
    return AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)


def build_missing_new_iphone_14_agent(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [_seminovo_item("iphone-14-roxo", "iPhone 14", "128 GB", 1940)]
    agent.cache.sealed_cache.items = []
    agent.cache.last_refresh = time.time()
    return agent


def build_iphone_18_pro_max_agent(tmp_path, *, include_ready_stock=True):
    agent = build_agent(tmp_path)
    agent.cache.items = (
        [
            _ready_sealed_item(
                "ready-18-pro-max-256",
                "iPhone 18 Pro Max",
                "256 GB",
                10000,
                "BORDO",
            ),
            _ready_sealed_item(
                "ready-18-pro-max-512",
                "iPhone 18 Pro Max",
                "512 GB",
                10590,
                "GLACIAL",
            ),
        ]
        if include_ready_stock
        else []
    )
    agent.cache.sealed_cache.items = [
        _sealed_item("sheet-18-pro-max-256", "iPhone 18 Pro Max", "256 GB", 10100),
        _sealed_item("sheet-18-pro-max-512", "iPhone 18 Pro Max", "512 GB", 11100),
        _sealed_item("sheet-18-pro-max-1tb", "iPhone 18 Pro Max", "1 TB", 14700),
    ]
    agent.cache.last_refresh = time.time()
    return agent


@pytest.mark.asyncio
async def test_missing_new_model_reports_absence_and_offers_seminovo_alternative(tmp_path):
    agent = build_missing_new_iphone_14_agent(tmp_path)

    decision = await agent.respond("quanto está o 14 novo de vcs?")

    normalized = _normalize(decision.reply)
    assert decision.handoff is False
    assert decision.product_references == []
    assert "nao localizei esse modelo novo/lacrado" in normalized
    assert "nem na lista de lacrados por encomenda" in normalized
    assert "nem entre os lacrados disponiveis no estoque" in normalized
    assert "iPhone 14" in decision.reply
    assert "SEMINOVO" in decision.reply
    assert "R$ 1.940,00" in decision.reply


@pytest.mark.asyncio
async def test_missing_ipad_seminovo_offers_new_ipads_instead_of_iphone_seminovos(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("iphone-13-pro-used", "iPhone 13 Pro", "128 GB", 2390),
        _ready_sealed_item("ipad-10-ready", "iPad 10", "64 GB", 2200),
    ]
    agent.cache.sealed_cache.items = [
        _sealed_item("ipad-11-new", "iPad 11 A16", "128 GB", 3100),
        _sealed_item("iphone-16-new", "iPhone 16", "128 GB", 4600),
    ]
    agent.cache.last_refresh = time.time()

    history = [
        {"role": "user", "content": "Boa noite"},
        {"role": "assistant", "content": "Boa noite! Como posso te ajudar?"},
        {"role": "user", "content": "Estou a procura de um ipad"},
        {"role": "user", "content": "10 ou 11"},
    ]
    decision = await agent.respond("Semi novo", history=history)

    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert "iPad 10" in decision.reply
    assert "iPad 11 A16" in decision.reply
    assert "NOVO LACRADO" in decision.reply.upper()
    assert "LACRADOS DISPONÍVEIS PARA PRONTA ENTREGA" in decision.reply.upper()
    assert "NOVOS LACRADOS POR ENCOMENDA" in decision.reply.upper()
    assert "IPHONE" not in decision.reply.upper()
    assert "SEMINOVOS DISPONÍVEIS PARA VENDA" not in decision.reply.upper()


@pytest.mark.asyncio
async def test_missing_ipad_seminovo_without_new_ipad_does_not_offer_iphone_seminovos(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("iphone-13-pro-used", "iPhone 13 Pro", "128 GB", 2390),
    ]
    agent.cache.sealed_cache.items = []
    agent.cache.last_refresh = time.time()

    decision = await agent.respond(
        "Semi novo",
        history=[
            {"role": "user", "content": "Estou a procura de um ipad"},
            {"role": "user", "content": "10 ou 11"},
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert "IPHONE" not in decision.reply.upper()
    normalized = _normalize(decision.reply)
    assert "tambem nao encontrei ipads novos disponiveis no catalogo" in normalized
    assert "seminovos disponiveis para venda" not in normalized


@pytest.mark.asyncio
async def test_missing_macbook_seminovo_offers_macbooks_by_order_not_iphone_seminovos(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("iphone-13-pro-used", "iPhone 13 Pro", "128 GB", 2390),
    ]
    agent.cache.sealed_cache.items = [
        _sealed_item("macbook-air-m4", "MacBook Air M4", "512 GB", 7800),
        _sealed_item("iphone-16-new", "iPhone 16", "128 GB", 4600),
    ]
    agent.cache.last_refresh = time.time()

    history = [
        {"role": "user", "content": "Olá tudo bem"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
    ]
    decision = await agent.respond(
        "Gostaria de saber se tem MacBook semi novo",
        history=history,
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert "MacBook Air M4" in decision.reply
    assert "NOVOS LACRADOS POR ENCOMENDA" in decision.reply.upper()
    assert "R$ 7.800,00" in decision.reply
    assert "IPHONE" not in decision.reply.upper()
    assert "SEMINOVOS DISPONÍVEIS PARA VENDA" not in decision.reply.upper()


@pytest.mark.asyncio
async def test_missing_macbook_seminovo_without_macbook_options_does_not_offer_iphones(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("iphone-13-pro-used", "iPhone 13 Pro", "128 GB", 2390),
    ]
    agent.cache.sealed_cache.items = []
    agent.cache.last_refresh = time.time()

    decision = await agent.respond("Gostaria de saber se tem MacBook semi novo")

    normalized = _normalize(decision.reply)
    assert decision.handoff is False
    assert "IPHONE" not in decision.reply.upper()
    assert "SEMINOVOS DISPONÍVEIS PARA VENDA" not in decision.reply.upper()
    assert "nao localizei opcoes de macbook seminovo disponiveis" in normalized
    assert "nao encontrei macbooks novos disponiveis" in normalized


@pytest.mark.asyncio
async def test_missing_multiple_family_seminovos_offers_each_requested_family(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("iphone-13-pro-used", "iPhone 13 Pro", "128 GB", 2390),
    ]
    agent.cache.sealed_cache.items = [
        _sealed_item("macbook-air-m4", "MacBook Air M4", "512 GB", 7800),
        _sealed_item("apple-watch-ultra-2", "Apple Watch Ultra 2", "49 mm", 4200),
        _sealed_item("iphone-16-new", "iPhone 16", "128 GB", 4600),
    ]
    agent.cache.last_refresh = time.time()

    decision = await agent.respond("Tem MacBook ou Apple Watch seminovo?")

    assert decision.handoff is False
    assert "MacBook Air M4" in decision.reply
    assert "Apple Watch Ultra 2" in decision.reply
    assert "IPHONE" not in decision.reply.upper()
    assert "SEMINOVOS DISPONÍVEIS PARA VENDA" not in decision.reply.upper()


@pytest.mark.asyncio
async def test_missing_ipad_variant_keeps_other_ipad_seminovos_in_alternatives(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("ipad-air-5-used", "iPad Air 5", "64 GB", 2100),
        _seminovo_item("iphone-13-pro-used", "iPhone 13 Pro", "128 GB", 2390),
    ]
    agent.cache.sealed_cache.items = [
        _sealed_item("ipad-11-new", "iPad 11 A16", "128 GB", 3100),
    ]
    agent.cache.last_refresh = time.time()

    decision = await agent._try_unavailable_seminew_alternative(
        "iPad 10 ou 11 128 GB seminovo"
    )

    assert decision is not None
    normalized = _normalize(decision.reply)
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert "IPAD AIR 5" in decision.reply.upper()
    assert "SEMINOVO" in decision.reply.upper()
    assert "IPAD 11 A16" in decision.reply.upper()
    assert "IPHONE" not in decision.reply.upper()
    assert "nao localizei opcoes de ipad seminovo disponiveis" not in normalized


@pytest.mark.asyncio
@pytest.mark.parametrize("include_new_stock", [False, True])
async def test_new_models_followup_does_not_fall_back_to_previous_seminovo_list(
    tmp_path, include_new_stock
):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("iphone-16-pro-max-used", "iPhone 16 Pro Max", "256 GB", 5170)
    ]
    agent.cache.sealed_cache.items = (
        [_sealed_item("iphone-18-pro-max-sealed", "iPhone 18 Pro Max", "256 GB", 10100)]
        if include_new_stock
        else []
    )
    history = [
        {"role": "user", "content": "Quais opções de iPhone 16 Pro Max seminovo?"},
        {
            "role": "assistant",
            "content": (
                "IPHONE 16 PRO MAX\n"
                "• TITÂNIO DESERTO - 256GB - SEMINOVO — R$ 5.170,00 | Bat: 89%"
            ),
        },
    ]

    decision = await agent.respond("E os modelos novos disponíveis?", history=history)

    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert "SEMINOVO" not in decision.reply.upper()
    assert "IPHONE 16 PRO MAX" not in decision.reply.upper()
    if include_new_stock:
        assert "IPHONE 18 PRO MAX" in decision.reply.upper()
        assert "NOVOS LACRADOS POR ENCOMENDA" in decision.reply.upper()
    else:
        assert "modelos novos/lacrados" in _normalize(decision.reply)


@pytest.mark.asyncio
async def test_new_or_seminovo_model_list_keeps_both_requested_conditions(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.sealed_cache.items = [
        _sealed_item("iphone-18-pro-max-sealed", "iPhone 18 Pro Max", "256 GB", 10100)
    ]

    decision = await agent.respond("Quais modelos novos ou seminovos disponíveis?")

    assert decision.handoff is False
    assert "IPHONE 15 PLUS" in decision.reply.upper()
    assert "SEMINOVO" in decision.reply.upper()
    assert "IPHONE 18 PRO MAX" in decision.reply.upper()
    assert "NOVOS LACRADOS POR ENCOMENDA" in decision.reply.upper()


def _model_range_seminovo_agent(tmp_path, *, include_sealed: bool):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item(
            f"iphone-{model}-256-seminovo",
            f"iPhone {model}",
            "256 GB",
            3000 + model * 100,
        )
        for model in (13, 14, 15, 16, 17)
    ]
    agent.cache.sealed_cache.items = (
        [
            _sealed_item(
                f"iphone-{model}-256-lacrado",
                f"iPhone {model}",
                "256 GB",
                5000 + model * 100,
            )
            for model in (13, 14, 15, 16, 17)
        ]
        if include_sealed
        else []
    )
    agent.cache.last_refresh = time.time()
    return agent


@pytest.mark.asyncio
async def test_iphone_range_from_14_through_16_is_not_read_as_a_budget(tmp_path):
    agent = _model_range_seminovo_agent(tmp_path, include_sealed=False)
    greeting_history = [
        {"role": "user", "content": "Olá boa noite\nTudo bemm?"},
        {
            "role": "assistant",
            "content": "Olá, boa noite! Tudo bem por aqui 😊 E com você? Como posso ajudar?",
        },
    ]
    first_message = (
        "Gostaria de ver quais iPhones vocês têm disponível do 14 até o 16, "
        "com 256G e o mais próximo do 100%"
    )
    first = await agent.respond(first_message, history=greeting_history)

    assert first.handoff is False
    assert set(first.product_references) == {
        "iphone-14-256-seminovo",
        "iphone-15-256-seminovo",
        "iphone-16-256-seminovo",
    }, first.reply
    assert "R$ 16,00" not in first.reply
    assert first.image_urls == []


@pytest.mark.asyncio
async def test_hyphenated_seminovo_model_list_stays_in_used_inventory(tmp_path):
    agent = _model_range_seminovo_agent(tmp_path, include_sealed=True)
    greeting_history = [
        {"role": "user", "content": "Olá boa noite\nTudo bemm?"},
        {
            "role": "assistant",
            "content": "Olá, boa noite! Tudo bem por aqui 😊 E com você? Como posso ajudar?",
        },
    ]
    first_message = (
        "Gostaria de ver quais iPhones vocês têm disponível do 14 até o 16, "
        "com 256G e o mais próximo do 100%"
    )
    observed_first_reply = (
        "Não localizei aparelhos disponíveis até R$ 16,00 256GB. "
        "Posso procurar em uma faixa maior ou em outro modelo?"
    )
    second_message = (
        "Quero saber quais modelos vcs tem disponível entre o 14, 15 e 16 "
        "de 256GB semi-novo"
    )
    second = await agent.respond(
        second_message,
        history=[
            *greeting_history,
            {"role": "user", "content": first_message},
            {"role": "assistant", "content": observed_first_reply},
        ],
    )

    assert second.handoff is False
    assert set(second.product_references) == {
        "iphone-14-256-seminovo",
        "iphone-15-256-seminovo",
        "iphone-16-256-seminovo",
    }, second.reply
    assert "SEMINOVO" in second.reply.upper()
    assert "LACRADO" not in second.reply.upper()
    assert second.image_urls == []


@pytest.mark.asyncio
async def test_singular_new_model_followup_keeps_previous_model_scope(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("iphone-16-pro-max-used", "iPhone 16 Pro Max", "256 GB", 5170)
    ]
    agent.cache.sealed_cache.items = []
    history = [
        {"role": "user", "content": "Quais opções de iPhone 16 Pro Max seminovo?"},
        {
            "role": "assistant",
            "content": "iPhone 16 Pro Max, 256 GB, seminovo por R$ 5.170,00.",
        },
    ]

    decision = await agent.respond("E o modelo novo disponível?", history=history)

    assert decision.handoff is False
    assert decision.product_references == []
    assert "nao localizei esse modelo novo/lacrado" in _normalize(decision.reply)
    assert "IPHONE 16 PRO MAX" in decision.reply.upper()
    assert "SEMINOVO" in decision.reply.upper()


@pytest.mark.asyncio
async def test_iphone_17_mixed_condition_request_includes_sealed_by_order_option(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.sealed_cache.items = [
        _sealed_item("sheet:iphone-17", "iPhone 17", "256 GB", 5900),
    ]

    decision = await agent.respond(
        "Bom dia gostaria de saber o valor do iPhone 17 normal, lacrado e semi novo se tiver tb"
    )

    assert decision.handoff is False
    assert decision.product_references == ["sheet:iphone-17"]
    assert "iPhone 17" in decision.reply
    assert "256 GB" in decision.reply
    assert "R$ 5.900,00" in decision.reply
    assert "Novos lacrados por encomenda" in decision.reply
    assert "iPhone 15 Plus" not in decision.reply
    assert "nao localizei esse modelo novo/lacrado" not in _normalize(decision.reply)


@pytest.mark.parametrize(
    ("message", "history"),
    [
        ("Gostaria de cotar o iPhone 18 Pro Max", []),
        (
            "Na verdade queria o 18 Pro Max",
            [
                {
                    "role": "user",
                    "content": "Vou ver pra comprar o iPhone 17 Pro Max ou o iPad Pro",
                },
                {
                    "role": "assistant",
                    "content": (
                        "Para o iPhone 17 Pro Max, temos 256 GB por R$ 8.100. "
                        "O iPad Pro não aparece entre os modelos disponíveis. "
                        "Quer que eu veja uma capacidade ou cor específica?"
                    ),
                },
            ],
        ),
        (
            "18 mesmo",
            [
                {"role": "user", "content": "Gostaria de cotar o iPhone 18 Pro Max"},
                {
                    "role": "assistant",
                    "content": (
                        "Não encontrei o iPhone 18 Pro Max cadastrado para cotação. "
                        "Você quis dizer outro modelo, como o iPhone 17 Pro Max?"
                    ),
                },
            ],
        ),
    ],
)
async def test_iphone_18_pro_max_quote_includes_ready_stock_before_order_options(
    tmp_path,
    message,
    history,
):
    agent = build_iphone_18_pro_max_agent(tmp_path)

    decision = await agent.respond(message, history=history)

    assert decision.handoff is False
    assert set(decision.product_references) == {
        "ready-18-pro-max-256",
        "ready-18-pro-max-512",
        "sheet-18-pro-max-256",
        "sheet-18-pro-max-512",
        "sheet-18-pro-max-1tb",
    }
    ready_heading = "Lacrados disponíveis para pronta entrega:"
    order_heading = "Novos lacrados por encomenda:"
    assert ready_heading in decision.reply
    assert order_heading in decision.reply
    assert decision.reply.index(ready_heading) < decision.reply.index(order_heading)


@pytest.mark.asyncio
@pytest.mark.parametrize("include_ready_stock", [True, False])
async def test_whatsapp_batch_model_and_capacity_quote(tmp_path, include_ready_stock):
    agent = build_iphone_18_pro_max_agent(tmp_path, include_ready_stock=include_ready_stock)

    decision = await agent.respond("Bom dia irmão!\nO 18 pro max\nDe 512")

    assert decision.handoff is False
    ready, _, order = decision.reply.partition("Novos lacrados por encomenda:")
    assert "R$ 11.100,00" in order
    assert "R$ 11.100,00" not in ready
    expected_references = ["sheet-18-pro-max-512"]
    if include_ready_stock:
        expected_references.insert(0, "ready-18-pro-max-512")
        assert "Lacrados disponíveis para pronta entrega:" in ready
        assert "R$ 10.590,00" in ready
    else:
        assert "pronta entrega" not in decision.reply.lower()
    assert decision.product_references == expected_references


@pytest.mark.asyncio
async def test_iphone_18_pro_max_quote_does_not_claim_ready_stock_when_none_exists(tmp_path):
    agent = build_iphone_18_pro_max_agent(tmp_path, include_ready_stock=False)

    decision = await agent.respond("Gostaria de cotar o iPhone 18 Pro Max")

    assert decision.handoff is False
    assert set(decision.product_references) == {
        "sheet-18-pro-max-256",
        "sheet-18-pro-max-512",
        "sheet-18-pro-max-1tb",
    }
    assert "Lacrados disponíveis para pronta entrega:" not in decision.reply
    assert "Novos lacrados por encomenda:" in decision.reply


@pytest.mark.asyncio
async def test_explicit_current_iphone_price_request_uses_catalog_before_price_policy(tmp_path):
    agent = build_iphone_18_pro_max_agent(tmp_path)
    history = [
        {"role": "user", "content": "Boa tarde"},
        {
            "role": "user",
            "content": "Os aparelhos de vocês são na versão americana?",
        },
        {
            "role": "assistant",
            "content": "Boa tarde! 😊 Como posso te ajudar?",
        },
    ]

    decision = await agent.respond(
        "E qual é o valor atual do iPhone 18 Pro Max bordo",
        history=history,
    )

    assert decision.handoff is False
    assert decision.product_references == ["ready-18-pro-max-256"]
    assert "BORDO" in decision.reply
    assert "R$ 10.000,00" in decision.reply
    assert "os preços podem ser alterados" not in _normalize(decision.reply)


@pytest.mark.asyncio
async def test_new_condition_followup_excludes_seminovo_when_customer_rejects_it(tmp_path):
    agent = build_missing_new_iphone_14_agent(tmp_path)
    history = []
    decisions = []

    for message in ("quanto está o 14 novo de vcs?", "novo vcs tem?", "novo", "sem ser seminovo"):
        prior_history = list(history)
        history.extend(
            [
                {"role": "user", "content": message},
            ]
        )
        decision = await agent.respond(message, history=prior_history)
        history.append({"role": "assistant", "content": decision.reply})
        decisions.append(decision)

    normalized = _normalize(decision.reply)
    assert decision.handoff is False
    assert decision.product_references == []
    assert "nao localizei esse modelo novo/lacrado" in normalized
    assert "nem na lista de lacrados por encomenda" in normalized
    assert "nem entre os lacrados disponiveis no estoque" in normalized
    assert "SEMINOVO" in decision.reply
    assert all(item.handoff is False for item in decisions)
    assert all(item.product_references == [] for item in decisions)


@pytest.mark.asyncio
@pytest.mark.parametrize("has_ready_sealed_stock", [True, False])
async def test_new_followup_after_mixed_ready_request_keeps_condition_and_delivery_scope(
    tmp_path, has_ready_sealed_stock
):
    agent = build_agent(tmp_path)
    seminovos = [
        _seminovo_item("iphone-15-128-used", "iPhone 15", "128 GB", 2820),
        _seminovo_item("iphone-15-256-used", "iPhone 15", "256 GB", 2890),
        _seminovo_item("iphone-16-128-used", "iPhone 16", "128 GB", 3750),
        _seminovo_item("iphone-16-256-used", "iPhone 16", "256 GB", 3850),
    ]
    for item, color, battery in zip(
        seminovos,
        ("AZUL", "VERDE", "PRETO", "PRETO"),
        (86, 87, 90, 88),
    ):
        item.color = color
        item.battery_health = battery
        item.search_text = f"{item.name} {color} {item.capacity} celular seminovo"
    agent.cache.items = seminovos
    if has_ready_sealed_stock:
        agent.cache.items.extend(
            [
                _ready_sealed_item("iphone-16-128-ready", "iPhone 16", "128 GB", 4600),
                _ready_sealed_item("iphone-16-256-ready", "iPhone 16", "256 GB", 4800),
            ]
        )
    agent.cache.sealed_cache.items = (
        [
            _sealed_item("iphone-16-128-by-order", "iPhone 16", "128 GB", 4500),
            _sealed_item("iphone-16-256-by-order", "iPhone 16", "256 GB", 4700),
        ]
        if has_ready_sealed_stock
        else []
    )
    agent.cache.last_refresh = time.time()
    history = [
        {
            "role": "user",
            "content": (
                "Estou procurando um iPhone novo ou semi para compra. Voltei de viagem hoje "
                "e acabei perdendo o meu... Não consegui rastrear. Quais modelos você tem "
                "a pronta entrega? 15/16/17. Novo ou semi."
            ),
        },
        {
            "role": "assistant",
            "content": (
                "Sim 😊 Encontrei estas opções de iPhone disponíveis:\n"
                "• IPHONE 15 — AZUL — 128GB — SEMINOVO — R$ 2.820,00 | Bat: 86%\n"
                "• IPHONE 15 — VERDE — 256GB — SEMINOVO — R$ 2.890,00 | Bat: 87%\n"
                "• IPHONE 16 — PRETO — 128GB — SEMINOVO — R$ 3.750,00 | Bat: 90%\n"
                "• IPHONE 16 — PRETO — 256GB — SEMINOVO — R$ 3.850,00 | Bat: 88%"
            ),
        },
    ]

    decision = await agent.respond("E novo?", history=history)

    assert decision.handoff is False
    assert decision.image_urls == []
    assert "SEMINOVO" not in decision.reply.upper()
    if has_ready_sealed_stock:
        assert set(decision.product_references) == {
            "iphone-16-128-ready",
            "iphone-16-256-ready",
        }
        assert "LACRADO" in decision.reply.upper()
        assert "4.600,00" in decision.reply
        assert "4.800,00" in decision.reply
    else:
        assert decision.product_references == []
        assert "Não localizei esse modelo a pronta entrega" in decision.reply


@pytest.mark.asyncio
async def test_missing_lacrado_followup_offers_catalog_alternatives_without_handoff(tmp_path):
    agent = build_agent(tmp_path)

    decision = await agent.respond(
        "Qual e o valor do lacrado?",
        history=[
            {
                "role": "user",
                "content": "Ola boa tarde ... qual o valor do iPhone 15 plus Rosa?",
            },
            {
                "role": "assistant",
                "content": (
                    "Temos o iPhone 15 Plus Rosa, 128GB, seminovo por R$ 2.830,00. "
                    "Esta disponivel e com 88% de saude da bateria."
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "atendente" not in _normalize(decision.reply)
    assert "nao localizei" in _normalize(decision.reply)
    assert "iPhone 15 Plus" in decision.reply
    assert "SEMINOVO" in decision.reply
    assert "iPhone 16" in decision.reply
    assert decision.reply.count("NOVO LACRADO") == 1


@pytest.mark.asyncio
async def test_battery_followup_for_unavailable_model_reports_stock_and_alternatives(tmp_path):
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=None,
    )
    cache.items = [
        _seminovo_item("iphone-15-rosa", "iPhone 15", "128 GB", 2920),
        _seminovo_item("iphone-16e-rosa", "iPhone 16e", "128 GB", 2660),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Esse 15 plus, está quanto de bateria?",
        history=[
            {
                "role": "assistant",
                "content": (
                    "• iPhone 15 128gb: R$ 2.920,00 (18x de R$ 200,77)\n"
                    "• iPhone 15 Plus 128gb: R$ 2.830,00 (18x de R$ 194,58)\n"
                    "Qual você prefere?"
                ),
            }
        ],
    )

    normalized = _normalize(decision.reply)
    assert decision.handoff is False
    assert "vou confirmar" not in normalized
    assert "nao localizei" in normalized
    assert "iphone 15 plus" in normalized
    assert "iphone 16 e" in normalized


@pytest.mark.asyncio
async def test_missing_explicit_lacrado_offers_other_catalog_models_without_handoff(tmp_path):
    agent = build_agent(tmp_path)

    decision = await agent.respond("Tem iPhone 15 Plus lacrado?")

    assert decision.handoff is False
    assert "atendente" not in _normalize(decision.reply)
    assert "iPhone 16" in decision.reply
    assert "NOVO LACRADO" in decision.reply
    assert decision.reply.count("NOVO LACRADO") == 1


@pytest.mark.asyncio
async def test_500gb_request_matches_512gb_ready_sealed_phone(tmp_path):
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=None,
    )
    cache.items = [
        _ready_sealed_item(
            "mp:iphone-17-pro-max-512-azul",
            "iPhone 17 Pro Max",
            "512 GB",
            8700,
        )
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Ainda tem disponível o 17 pro max 500GB na cor azul intenso? Lacrado"
    )

    normalized = _normalize(decision.reply)
    assert decision.handoff is False
    assert decision.product_references == ["mp:iphone-17-pro-max-512-azul"]
    assert "não localizei" not in normalized
    assert "iPhone 17 Pro Max" in decision.reply
    assert "512 GB" in decision.reply
    assert "LACRADO" in decision.reply


@pytest.mark.asyncio
async def test_lacrado_alternatives_keep_ready_and_ordered_same_model_sections(tmp_path):
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    sealed = SealedCatalog()
    sealed.items = [
        _sealed_item(
            "sheet:iphone-17-pro-max-256",
            "iPhone 17 Pro Max",
            "256 GB",
            8000,
        ),
        _sealed_item(
            "sheet:iphone-17-pro-max-512",
            "iPhone 17 Pro Max",
            "512 GB",
            8700,
        ),
        _sealed_item("sheet:iphone-17", "iPhone 17", "256 GB", 5600),
    ]
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=sealed,
    )
    cache.items = [
        _ready_sealed_item(
            "mp:iphone-17-pro-max-256-prata",
            "iPhone 17 Pro Max",
            "256 GB",
            7460,
            "PRATEADO",
        ),
        _ready_sealed_item(
            "mp:iphone-17-pro-max-512-laranja",
            "iPhone 17 Pro Max",
            "512 GB",
            8700,
            "LARANJA-CÓSMICO",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond("Tem iPhone 17 Pro Max 1 TB lacrado?")

    assert decision.handoff is False
    assert "Seminovos disponíveis para venda" not in decision.reply
    ready_heading = "Lacrados disponíveis para pronta entrega"
    order_heading = "Novos lacrados por encomenda"
    assert ready_heading in decision.reply
    assert order_heading in decision.reply
    assert decision.reply.count("iPhone 17 Pro Max") == 2
    assert decision.reply.index(ready_heading) < decision.reply.index(order_heading)
    ready_section = decision.reply.split(ready_heading, 1)[1].split(order_heading, 1)[0]
    order_section = decision.reply.split(order_heading, 1)[1]
    assert "256 GB" in ready_section and "512 GB" in ready_section
    assert "256 GB" in order_section and "512 GB" in order_section


@pytest.mark.asyncio
async def test_plural_lacrado_price_followup_lists_complete_sealed_catalog(tmp_path):
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    sealed = SealedCatalog()
    sealed.items = [
        _sealed_item("iphone-15-lacrado", "iPhone 15", "128 GB", 4000),
        _sealed_item("iphone-16e-lacrado", "iPhone 16e", "128 GB", 4200),
        _sealed_item("iphone-16-plus-lacrado", "iPhone 16 Plus", "256 GB", 4800),
        _sealed_item("iphone-16-pro-max-lacrado", "iPhone 16 Pro Max", "256 GB", 5500),
    ]
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=sealed,
    )
    cache.items = []
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Quanto estão os lacrados?",
        history=[
            {"role": "user", "content": "Qual o valor do iPhone 15?"},
            {
                "role": "assistant",
                "content": "Temos o iPhone 15, 128 GB, seminovo por R$ 2.830,00.",
            },
            {"role": "user", "content": "Do treze pra cima"},
            {
                "role": "assistant",
                "content": (
                    "Do iPhone 13 pra cima, com bateria de 90% ou mais, temos: "
                    "iPhone 13 Pro Max; iPhone 16e; iPhone 16 Plus; iPhone 16 Pro Max. "
                    "Também temos modelos lacrados do iPhone 15 em diante, mas neles a bateria não se aplica."
                ),
            },
        ],
    )

    assert decision.handoff is False
    for model in ("iPhone 15", "iPhone 16e", "iPhone 16 Plus", "iPhone 16 Pro Max"):
        assert model in decision.reply
    assert decision.reply.count("NOVO LACRADO") == 4
    assert "SEMINOVO" not in decision.reply.upper()


def build_accessory_agent(tmp_path):
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    sealed = SealedCatalog()
    sealed.items = [
        _sealed_item("sheet:bot:8", "Fonte Tipo-C 20W original", "-", 150),
    ]
    sealed.items[0].search_text = "fonte tipo c 20w original carregador novo lacrado"
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=sealed,
    )
    cache.items = []
    cache.last_refresh = time.time()
    return AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)


def build_phone_and_accessory_agent(tmp_path):
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    sealed = SealedCatalog()
    sealed.items = [
        _sealed_item("sheet:bot:8", "Fonte Tipo-C 20W original", "-", 150),
    ]
    sealed.items[0].search_text = "fonte tipo c 20w original carregador novo lacrado"
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=sealed,
    )
    cache.items = [_seminovo_item("phone:15-pro", "iPhone 15 Pro", "128 GB", 3460)]
    cache.last_refresh = time.time()
    return AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)


@pytest.mark.asyncio
async def test_source_question_uses_the_sealed_catalog_without_handoff(tmp_path):
    agent = build_accessory_agent(tmp_path)

    decision = await agent.respond("Vc vende apenas a fonte original do iPhone?")

    assert decision.handoff is False
    assert decision.product_references == ["sheet:bot:8"]
    assert "Fonte Tipo-C 20W original" in decision.reply
    assert "NOVO LACRADO" in decision.reply
    assert "R$ 150,00" in decision.reply


@pytest.mark.asyncio
async def test_plural_type_c_charger_price_uses_the_sealed_catalog(tmp_path):
    agent = build_accessory_agent(tmp_path)

    decision = await agent.respond("gostaria de saber o valor de carregadores tipo C")

    assert decision.handoff is False
    assert decision.product_references == ["sheet:bot:8"]
    assert "Fonte Tipo-C 20W original" in decision.reply
    assert "NOVO LACRADO" in decision.reply
    assert "R$ 150,00" in decision.reply
    assert "SEMINOVO" not in decision.reply.upper()


@pytest.mark.asyncio
async def test_plural_source_value_question_does_not_return_full_iphone_list(tmp_path):
    agent = build_accessory_agent(tmp_path)

    decision = await agent.respond("Gostaria de saber sobre valores de fonte para iPhones")

    assert decision.handoff is False
    assert decision.product_references == ["sheet:bot:8"]
    assert "Fonte Tipo-C 20W original" in decision.reply
    assert "R$ 150,00" in decision.reply
    assert "lista completa" not in _normalize(decision.reply)


@pytest.mark.asyncio
async def test_carregador_followup_uses_the_sealed_catalog(tmp_path):
    agent = build_accessory_agent(tmp_path)

    decision = await agent.respond(
        "Carregador",
        history=[
            {"role": "user", "content": "Vc vende apenas a fonte original do iPhone?"},
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == ["sheet:bot:8"]
    assert "Fonte Tipo-C 20W original" in decision.reply


@pytest.mark.asyncio
async def test_charger_inclusion_question_uses_accessories_policy_without_listing_catalog(tmp_path):
    agent = build_agent(tmp_path)

    decision = await agent.respond(
        "Vem com carregador?",
        history=[
            {"role": "user", "content": "Queria saber se tem o iPhone 13 de 128 GB"},
            {
                "role": "assistant",
                "content": (
                    "No momento, não localizei esse produto seminovo disponível no sistema. "
                    "Segue a lista dos seminovos disponíveis para você escolher: iPhone 15 Plus."
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert "lista completa" not in _normalize(decision.reply)
    assert "cabo e fonte novos" in decision.reply
    assert "apenas o cabo original" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("box_word", ["caixa", "caixinha"])
async def test_catalog_box_question_avoids_trade_evaluation(tmp_path, box_word):
    agent = build_agent(tmp_path)
    text = f"Esse iPhone vem com a {box_word}?"
    image_description = (
        "iPhone 16 Plus 128 GB ultramarino — R$ 3.860,00 — "
        "bateria 100% — 3 meses de garantia"
    )
    history = [
        {"role": "user", "content": "Olá boa noite"},
        {
            "role": "assistant",
            "content": "Olá, boa noite! 😊 Como posso te ajudar?",
        },
    ]

    assert is_trade_in_request(f"{text} {image_description}") is False

    decision = await agent.respond(
        text,
        history=history,
        image_description=image_description,
    )

    assert decision.reply == CATALOG_BUYER_DETAILS_REPLY
    assert decision.handoff is True
    assert decision.handoff_reason == CATALOG_BUYER_DETAILS_REASON
    assert decision.product_references == []
    assert decision.image_urls == []

    accompanied_box_profile = (
        "Tenho um iPhone 13, 128gb, bateria 88% e acompanha caixa"
    )
    assert is_trade_in_request(accompanied_box_profile) is True
    profile_decision = await agent.respond(accompanied_box_profile, history=history)
    assert profile_decision.reply == TRADE_IN_FORM
    assert profile_decision.handoff is False
    assert profile_decision.product_references == []
    assert profile_decision.image_urls == []
    assert is_trade_in_request(
        "eu tenho um 16 plus rosa, bateria 93%, funciona tudo, tem caixa"
    ) is True


@pytest.mark.asyncio
async def test_purchase_accessory_inclusion_question_does_not_open_trade_in_form(tmp_path):
    agent = build_agent(tmp_path)
    query = "na compra de um iphone, acompanha alguma coisa? como capa, película e carregador?"

    assert is_trade_in_request(query) is False

    decision = await agent.respond(
        query,
        history=[
            {"role": "user", "content": "ola, boa tarde"},
            {"role": "assistant", "content": "Olá, boa tarde! 😊 Como posso ajudar?"},
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert "lista de avaliação" not in _normalize(decision.reply)
    assert "capinha, película e protetor de câmera por R$ 10,00 cada" in decision.reply
    assert "cabo e fonte novos, homologados pela Anatel" in decision.reply
    assert "apenas o cabo original" in decision.reply


@pytest.mark.asyncio
async def test_type_c_purchase_reason_keeps_the_iphone_context(tmp_path):
    agent = build_phone_and_accessory_agent(tmp_path)

    decision = await agent.respond(
        "Acho melhor o iPhone 15 Pro porque o carregador já é tipo C, né?",
        history=[
            {
                "role": "assistant",
                "content": "iPhone 15 Pro, 128 GB, seminovo por R$ 3.460,00.",
            }
        ],
    )

    assert decision.handoff is False
    assert "iPhone 15 Pro" in decision.reply
    assert "Fonte Tipo-C 20W original" not in decision.reply
    assert "NOVO LACRADO" not in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "Vocês vendem carregador?",
        "Quanto custa a fonte?",
        "Quanto custa o carregador tipo C do iPhone 15 Pro?",
    ],
)
async def test_explicit_accessory_request_overrides_phone_history(tmp_path, query):
    agent = build_phone_and_accessory_agent(tmp_path)

    decision = await agent.respond(
        query,
        history=[
            {
                "role": "assistant",
                "content": "iPhone 15 Pro, 128 GB, seminovo por R$ 3.460,00.",
            }
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == ["sheet:bot:8"]
    assert "Fonte Tipo-C 20W original" in decision.reply
    assert "R$ 150,00" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "E aquele carregador por indução tem também?",
        "Aquele carregador magnético tem?",
    ],
)
async def test_specific_charger_type_does_not_match_type_c_source(tmp_path, query):
    agent = build_accessory_agent(tmp_path)

    decision = await agent.respond(query)

    assert decision.handoff is False
    assert decision.product_references == []
    assert "Fonte Tipo-C 20W original" not in decision.reply
    assert "nao localizei" in _normalize(decision.reply)


@pytest.mark.asyncio
async def test_capinha_price_question_does_not_reuse_source_history(tmp_path):
    agent = build_accessory_agent(tmp_path)

    decision = await agent.respond(
        "E capinha a partir de qual valor tem?",
        history=[
            {"role": "user", "content": "Vocês vendem a fonte tipo C?"},
            {
                "role": "assistant",
                "content": "Fonte Tipo-C 20W original — NOVO LACRADO — R$ 150,00",
            },
        ],
    )

    assert decision.handoff is False
    assert "R$ 10,00" in decision.reply
    assert "Fonte Tipo-C 20W original" not in decision.reply


@pytest.mark.asyncio
async def test_phone_only_and_separate_charger_question_uses_recent_seminovo_context(tmp_path):
    agent = build_agent(tmp_path)
    history = [
        {"role": "user", "content": "Poderiam me falar os valores das parcelas?"},
        {
            "role": "assistant",
            "content": (
                "Bom dia! O iPhone 14 Pro 256GB roxo profundo seminovo está disponível, "
                "com saúde da bateria de 96%. À vista: R$ 3.010,00."
            ),
        },
    ]

    decision = await agent.respond(
        "E vem somente o celular certo o carregador a parte vcs tem tbm",
        history=history,
    )

    reply = _normalize(decision.reply)
    assert decision.handoff is False
    assert decision.product_references == []
    assert "aparelhos seminovos acompanham cabo e fonte novos" in reply
    assert "homologados pela anatel" in reply
    assert "apenas o cabo original" not in reply
    assert "nao localizei uma opcao" not in reply


@pytest.mark.asyncio
@pytest.mark.parametrize("both_available", [False, True])
async def test_pro_max_payment_after_two_model_quote(tmp_path, both_available):
    agent = build_agent(tmp_path)
    agent.cache.sealed_cache.items = [
        _sealed_item("pm18", "iPhone 18 Pro Max", "256 GB", 9400),
        _sealed_item("pm18-large", "iPhone 18 Pro Max", "512 GB", 11000),
    ]
    agent.cache.sealed_cache.items[0].colors = "Bordô | Glacial | Preto | Prateado"
    if both_available:
        agent.cache.sealed_cache.items.append(
            _sealed_item("pm17", "iPhone 17 Pro Max", "256 GB", 8200)
        )
    history = []
    for text in [
        "Gostaria de ver os valores do iPhone 17 pro max 256gb\n"
        "Ou 18 pro max 256gb\n\nE condições de pagamento por favor",
        "E quais condições de pagamento?",
    ]:
        response = await agent.respond(text, history=history)
        assert "PIX" in response.reply.upper()
        history.extend([
            {"role": "user", "content": text},
            {"role": "assistant", "content": response.reply},
        ])
    quote = history[1]["content"]
    assert "iPhone 18 Pro Max" in quote and "9.400,00" in quote
    assert "iPhone 17 Pro Max" in quote
    assert ("8.200,00" in quote) == both_available

    decision = await agent.respond("Qual valor da parcela em 18x?", history=history)
    assert not decision.handoff
    assert "iPhone 18 Pro Max 256 GB" in decision.reply
    assert ("iPhone 17 Pro Max" in decision.reply) == both_available
    assert "512 GB" not in decision.reply
    assert "seminovo" not in decision.reply.lower()
    for count in range(1, 19):
        assert decision.reply.count(f"\n{count}x de R$") == (2 if both_available else 1)
    assert "18x de R$ 646,31" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("greeting", ["", "Boa tarde\n"])
async def test_two_available_models_then_credit_for_selected_phone(tmp_path, greeting):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("12a", "iPhone 12", "64 GB", 1300),
        _seminovo_item("12b", "iPhone 12", "256 GB", 1430),
        _seminovo_item("13", "iPhone 13", "128 GB", 1940),
        _seminovo_item("15", "iPhone 15", "128 GB", 2800),
    ]
    history = []

    async def ask(message):
        decision = await agent.respond(message, history=history)
        assert not decision.handoff
        history.extend([
            {"role": "user", "content": message},
            {"role": "assistant", "content": decision.reply},
        ])
        return decision

    both = await ask(greeting + "iPhone 12 é 13 disponível?")
    assert set(both.product_references) == {"12a", "12b", "13"}
    assert "iPhone 12" in both.reply and "iPhone 13" in both.reply
    selected = await ask("O 13 disponível ?")
    assert selected.product_references == ["13"]
    quote = await ask("Quais valores em 15x no crédito ?")
    assert "iPhone 13 128 GB" in quote.reply
    assert "iPhone 12" not in quote.reply and "iPhone 15" not in quote.reply
    assert "15x de R$ 154,70" in quote.reply
    for count in range(1, 19):
        assert f"\n{count}x de R$" in quote.reply


def test_copula_before_installments_does_not_add_model():
    from app.adapters.catalog_cache import _requested_iphone_model_keys

    assert _requested_iphone_model_keys("iPhone 12 é 13x?") == ((12, ""),)


@pytest.mark.asyncio
@pytest.mark.parametrize("base_available", [True, False])
async def test_normal_or_pro_max_then_next_generation(tmp_path, base_available):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item(str(i), "iPhone " + model, "128 GB", 1900 + i * 100)
        for i, model in enumerate(["13", "13 Pro", "13 Pro Max", "14", "14 Plus", "14 Pro", "14 Pro Max"])
        if base_available or model != "13"
    ]
    history = [
        {"role": "user", "content": "Oi tudo bem"},
        {"role": "assistant", "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?"},
    ]
    for message, expected in [
        ("Tem 13 normal ou pro max?", {"0", "2"} if base_available else {"2"}),
        ("Como ta os 14", {"3", "4", "5", "6"}),
    ]:
        decision = await agent.respond(message, history=history)
        if "13" in message:
            assert "iPhone 13 Pro Max" in decision.reply
            assert ("R$ 1.900,00" in decision.reply) == base_available
            assert ("iPhone 13 (modelo base)" in decision.reply) != base_available
        else:
            assert "R$ 2.200,00" in decision.reply
            assert "iPhone 13" not in decision.reply
        assert not decision.handoff
        assert set(decision.product_references) == expected
        history.extend([
            {"role": "user", "content": message},
            {"role": "assistant", "content": decision.reply},
        ])

@pytest.mark.asyncio
@pytest.mark.parametrize("available", [True, False])
async def test_price_normal_and_other_model_after_17e_purchase(tmp_path, available):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item(str(i), "iPhone " + model, "256 GB", 4140 + i * 100)
        for i, model in enumerate(["16", "17", "17e", "17 Pro"])
        if available or model != "17"
    ]
    decision = await agent.respond(
        "E queria saber o preço do 17 normal e do 16",
        history=[
            {"role": "user", "content": "Opa tudo bem\nEu comprei meu iPhone 17e com vocês"},
            {"role": "assistant", "content": "Opa, tudo bem! 😊 Que legal, obrigado por comprar com a gente. Como posso te ajudar com seu iPhone 17e?"},
        ],
    )
    assert "R$ 4.140,00" in decision.reply
    assert ("R$ 4.240,00" in decision.reply) == available, decision.reply
    assert "iPhone 17" in decision.reply, decision.reply
    assert set(decision.product_references) == ({"0", "1", "iphone-16-lacrado"} if available else {"0", "iphone-16-lacrado"})
    assert not decision.handoff


@pytest.mark.asyncio
@pytest.mark.parametrize(("number", "question", "expected"), [
    (11, "Tem 11 normal ou pro?", {"base", "pro"}),
    (12, "Tem o 12 mini ou o normal?", {"mini", "base"}),
    (15, "Qual o valor do 15 normal ou Plus?", {"base", "plus"}),
    (16, "Tem 16e ou Pro Max?", {"e", "max"}),
    (17, "17 Air, Pro e Pro Max?", {"air", "pro", "max"}),
    (18, "Tem iPhone 18 Pro ou Pro Max?", {"pro", "max"}),
    (20, "Tem 20 pro max ou normal?", {"max", "base"}),
])
async def test_shared_generation_stock(tmp_path, number, question, expected):
    agent = build_agent(tmp_path)
    agent.cache.sealed_cache.items = []
    agent.cache.items = [
        _seminovo_item(key, f"iPhone {number}{suffix}", "128 GB", 3000)
        for key, suffix in [
            ("base", ""), ("mini", " Mini"), ("plus", " Plus"), ("e", "e"),
            ("air", " Air"), ("pro", " Pro"), ("max", " Pro Max"),
        ]
    ]
    decision = await agent.respond(question)
    assert not decision.handoff
    assert set(decision.product_references) == expected, decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("number", [8, 11, 13, 16, 17, 18, 20])
async def test_generation_from_stock(tmp_path, number):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("base", f"iPhone {number}", "128 GB", 2000),
        _seminovo_item("sold", f"iPhone {number} Pro", "256 GB", 4000).model_copy(update={"quantity": 0}),
        _seminovo_item("other", "iPhone 15", "128 GB", 2500),
        _seminovo_item("ipad", f"iPad {number}", "128 GB", 3000),
        _seminovo_item("e", f"iPhone {number}e", "128 GB", 1800),
    ]
    agent.cache.sealed_cache.items = [_sealed_item("order", f"iPhone {number} Air", "256 GB", 5000)]
    decision = await agent.respond(f"Como estão os {number}?")
    assert set(decision.product_references) == {"base", "e", "order"}, decision.reply
    assert "POR ENCOMENDA" in decision.reply
    agent.cache.items = []
    agent.cache.sealed_cache.items = []
    empty = await agent.respond(f"Como estão os {number}?")
    assert not empty.product_references
    assert "Não localizei" in empty.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["X", "XR", "XS", "SE", "6s", "Air"])
async def test_named_generation_stock(tmp_path, model):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item(name, f"iPhone {name}", "128 GB", 1300)
        for name in ("X", "XR", "XS", "SE", "6s", "Air")
    ]
    decision = await agent.respond(f"Como estão os iPhones {model}?")
    assert decision.product_references == [model], decision.reply


@pytest.mark.asyncio
async def test_explicit_generation_and_no_substitution(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("15", "iPhone 15 Plus", "128 GB", 2500),
        _seminovo_item("14", "iPhone 14", "128 GB", 2000),
    ]
    decision = await agent.respond("Tem 15 normal ou Pro?")
    assert not decision.product_references
    assert "Plus" not in decision.reply and "14" not in decision.reply
    lineup = await agent.respond("Qual valor dos iPhones 15 todos eles pode passar pra mim")
    assert "iPhone 15 Plus" in lineup.reply
    assert "iPhone 14" not in lineup.reply and "iPhone 16" not in lineup.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(("constraint", "expected"), [
    ("até R$ 3.000", {"base", "order"}),
    ("para pronta entrega", {"base", "pro"}),
    ("seminovo até R$ 3.000", {"base"}),
    ("lacrado", {"order"}),
])
async def test_generation_respects_customer_constraints(tmp_path, constraint, expected):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("base", "iPhone 15", "128 GB", 2500),
        _seminovo_item("pro", "iPhone 15 Pro", "128 GB", 3800),
    ]
    agent.cache.sealed_cache.items = [_sealed_item("order", "iPhone 15 Plus", "128 GB", 2900)]
    history = [
        {"role": "user", "content": f"Quero iPhone 15 {constraint}"},
        {"role": "assistant", "content": "Qual iPhone 15 te interessa?"},
    ]
    decision = await agent.respond("Como estão os 15?", history=history)
    assert set(decision.product_references) == expected, decision.reply


@pytest.mark.asyncio
async def test_generation_respects_monthly_limit(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item("base", "iPhone 15", "128 GB", 2500),
        _seminovo_item("pro", "iPhone 15 Pro", "128 GB", 3800),
    ]
    history = [
        {"role": "user", "content": "Quero iPhone 15 em 12x de até R$ 300"},
        {"role": "assistant", "content": "Qual iPhone 15 te interessa?"},
    ]
    decision = await agent.respond("Como estão os 15?", history=history)
    assert decision.product_references == ["base"], decision.reply
    assert "12x de R$" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("available", [True, False])
async def test_gift_cheapest_per_model_without_commas(tmp_path, available):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _seminovo_item(model, "iPhone " + model, "128 GB", price)
        for model, price in [("12", 1400), ("13", 1790), ("14", 2110), ("15", 1300)]
        if available or model != "12"
    ] + [_seminovo_item("extra", "iPhone 13", "256 GB", 1980)]
    decision = await agent.respond(
        "Gostaria de saber o valor do 12 13 e 14\nOs mais em contas\nPra dar de presente pro meu filho",
        history=[
            {"role": "user", "content": "Bom dia"},
            {"role": "assistant", "content": "Bom dia! 😊 Como posso te ajudar?"},
        ],
    )
    assert set(decision.product_references) == ({"12", "13", "14"} if available else {"13", "14"}), decision.reply
    assert "1.790,00" in decision.reply and "2.110,00" in decision.reply
    assert "iPhone 12" in decision.reply
    assert ("1.400,00" in decision.reply) == available
    assert not decision.handoff


def test_compact_list_preserves_variants_and_excludes_installment_counts():
    from app.adapters.catalog_cache import _requested_iphone_model_keys

    assert _requested_iphone_model_keys("valor do 15 Pro 16 Plus ou 17 Pro Max") == (
        (15, "pro"), (16, "plus"), (17, "pro max"),
    )
    assert _requested_iphone_model_keys("iPhone 15 12 e 18x") == ((15, ""),)


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["Air", "Duo"])
async def test_named_iphone_batch_and_installments(tmp_path, model):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        _sealed_item("target", f"iPhone {model}", "256 GB", 5900),
        _sealed_item("other", "iPhone 17", "256 GB", 6500),
        _seminovo_item("used", "iPhone 13", "128 GB", 1790),
    ]
    query = f"Oii\nBoa tarde\nVcs tem o iPhone {model}\n?"
    decision = await agent.respond(query, history=[])
    assert decision.product_references == ["target"], decision.reply
    assert "5.900,00" in decision.reply and "encomenda" in decision.reply.lower()
    follow = await agent.respond(
        "Esse valor vcs parcelam em até quantas vezes?",
        history=[{"role": "user", "content": query}, {"role": "assistant", "content": decision.reply}],
    )
    assert f"iPhone {model}" in follow.reply and "5.900,00" in follow.reply
    assert all(f"{n}x de R$" in follow.reply.splitlines()[n + 2] for n in range(1, 19))
    assert not decision.handoff and not follow.handoff


def test_named_iphone_requires_iphone_family():
    from app.adapters.catalog_cache import _requested_iphone_model_keys

    for query in ("MacBook Air", "iPad Air", "AirPods", "iPhone e iPad Air"):
        assert not _requested_iphone_model_keys(query)

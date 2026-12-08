from __future__ import annotations

import json
import time

import httpx
import pytest

from app.adapters.catalog_cache import StoreCatalogCache
from app.adapters.zapi import ZapiClient
from app.agent import AgentService
from app.config import Settings
from app.faq import FAQStore
from app.schemas import InventoryItem
from app.trade_in import is_trade_in_request


class EmptyMercadoClient:
    async def fetch_all_inventory(self):
        return []


class FakeSealedCache:
    def __init__(self):
        self.items = [
            InventoryItem(
                external_id="sheet:iphone-16",
                name="iPhone 16",
                capacity="128 GB",
                price_brl=4600.0,
                source="google_sheets",
                condition="novo lacrado",
                search_text="iphone 16 128 gb novo lacrado",
            )
        ]

    async def search(self, query: str, limit: int = 5):
        return self.items[:limit]

    async def get(self, product_id: str):
        return next((item for item in self.items if item.external_id == product_id), None)


def build_cache(tmp_path, *, photos: bool = False):
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    item = InventoryItem(
        external_id="mp:iphone-15",
        name="iPhone 15",
        category="Celular",
        capacity="128 GB",
        price_brl=3400.0,
        quantity=1,
        availability="Disponível para venda",
        condition="seminovo",
        search_text="iphone 15 128 gb celular seminovo",
        photo_urls=["https://photos.example/iphone-15.jpg"] if photos else [],
    )
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=FakeSealedCache(),
    )
    cache.items = [item]
    cache.last_refresh = time.time()
    return cache, settings


@pytest.mark.asyncio
async def test_available_list_includes_complete_seminew_and_sealed_sections(tmp_path):
    cache, settings = build_cache(tmp_path)
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond("O que tem disponível?")

    assert decision.handoff is False
    assert "Seminovos disponíveis para venda" in decision.reply
    assert "iPhone 15" in decision.reply
    assert "Novos lacrados por encomenda" in decision.reply
    assert "iPhone 16" in decision.reply


@pytest.mark.asyncio
async def test_customer_looking_to_buy_iphone_gets_matching_catalog_options(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items[0] = cache.items[0].model_copy(
        update={
            "external_id": "mp:iphone-17",
            "name": "iPhone 17",
            "capacity": "256 GB",
            "search_text": "iphone 17 256 gb celular seminovo",
        }
    )
    cache.sealed_cache.items[0] = cache.sealed_cache.items[0].model_copy(
        update={
            "external_id": "sheet:iphone-17",
            "name": "iPhone 17",
            "capacity": "256 GB",
            "search_text": "iphone 17 256 gb novo lacrado",
        }
    )
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "Olá boa tarde\nTudo bem?\nMe chamo Lucas"},
        {
            "role": "assistant",
            "content": "Olá, Lucas! Boa tarde 😊 Tudo bem por aqui, e com você? Como podemos ajudar?",
        },
    ]
    request = "Estou procurando para compra iPhone 17 256 GB"
    decision = await agent.respond(request, history=history)

    assert not is_trade_in_request(request)
    assert decision.handoff is False
    assert "iPhone 17" in decision.reply
    assert "256 GB" in decision.reply
    assert "seminovo" in decision.reply.lower()
    assert "lacrado" in decision.reply.lower()
    assert "lista de avaliação" not in decision.reply
    assert is_trade_in_request("Vocês compram iPhone 17 256 GB?")
    assert is_trade_in_request(f"Vocês compram iPhone 14? {request}")
    assert is_trade_in_request(f"{request}. Vocês compram iPhone 14?")
    assert is_trade_in_request(
        "Estou procurando para compra iPhone 17 256 GB e quero dar meu iPhone 14 na troca"
    )


@pytest.mark.asyncio
async def test_available_list_includes_ready_sealed_mercado_stock_separately(tmp_path):
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    sealed = FakeSealedCache()
    sealed.items.append(
        InventoryItem(
            external_id="sheet:iphone-17-pro-max-256",
            name="iPhone 17 Pro Max",
            category="Novo lacrado",
            capacity="256 GB",
            price_brl=7900.0,
            source="google_sheets",
            condition="novo lacrado",
            search_text="iphone 17 pro max 256 gb novo lacrado",
        )
    )
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=sealed,
    )
    cache.items = [
        InventoryItem(
            external_id="mp:iphone-17-pro-max-256-prateado",
            name="iPhone 17 Pro Max",
            category="Celular",
            capacity="256 GB",
            color="PRATEADO",
            price_brl=7460.0,
            quantity=2,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="LACRADO",
            search_text="iphone 17 pro max 256 gb prateado celular lacrado",
        ),
        InventoryItem(
            external_id="mp:iphone-17-pro-max-512-laranja",
            name="iPhone 17 Pro Max",
            category="Celular",
            capacity="512 GB",
            color="LARANJA-CÓSMICO",
            price_brl=8700.0,
            quantity=1,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="LACRADO",
            search_text="iphone 17 pro max 512 gb laranja cosmico celular lacrado",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond("O que tem disponível?")

    assert decision.handoff is False
    assert "Lacrados disponíveis para pronta entrega" in decision.reply
    assert "PRATEADO" in decision.reply
    assert "256 GB" in decision.reply
    assert "2 unidades" in decision.reply
    assert "LARANJA-CÓSMICO" in decision.reply
    assert "512 GB" in decision.reply
    assert "Novos lacrados por encomenda" in decision.reply
    assert "iPhone 17 Pro Max" in decision.reply


@pytest.mark.asyncio
async def test_specific_availability_orders_requested_capacities_numerically(tmp_path):
    cache, settings = build_cache(tmp_path)
    capacities = ["1 TB", "64 GB", "512 GB", "128 GB", "256 GB"]
    cache.items = [
        InventoryItem(
            external_id=f"mp:iphone-17-pro-max-{capacity.lower().replace(' ', '')}",
            name=f"iPhone 17 Pro Max {capacity.replace(' ', '')}",
            category="Celular",
            capacity=capacity,
            color="PRETO",
            price_brl=7000.0,
            quantity=1,
            availability="Disponível para venda",
            condition="SEMINOVO",
            search_text=f"iphone 17 pro max {capacity} preto celular seminovo",
        )
        for capacity in capacities
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "O iPhone 17 Pro Max está disponível nas capacidades 1 TB, 64 GB, "
        "512 GB, 128 GB e 256 GB?"
    )
    expected = ["64 GB", "128 GB", "256 GB", "512 GB", "1 TB"]
    positions = [decision.reply.index(f"— {capacity} —") for capacity in expected]
    expected_references = [
        f"mp:iphone-17-pro-max-{capacity.lower().replace(' ', '')}" for capacity in expected
    ]

    assert decision.handoff is False
    assert decision.product_references == expected_references
    assert positions == sorted(positions)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "Quais celulares lacrados vcs tem?",
        "Oi boa tarde qual e valor dos telefones lacrado",
    ],
)
async def test_sealed_cell_phone_list_returns_only_iphones_from_both_sources(tmp_path, query):
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    sealed = FakeSealedCache()
    sealed.items.extend(
        [
            InventoryItem(
                external_id="sheet:iphone-17",
                name="iPhone 17",
                category="Novo lacrado",
                capacity="256 GB",
                price_brl=5600.0,
                source="google_sheets",
                condition="novo lacrado",
                search_text="iphone 17 256 gb novo lacrado",
            ),
            InventoryItem(
                external_id="sheet:airpods-4",
                name="AirPods 4 com ANC",
                category="Novo lacrado",
                price_brl=1500.0,
                source="google_sheets",
                condition="novo lacrado",
                search_text="airpods 4 com anc novo lacrado",
            ),
            InventoryItem(
                external_id="sheet:apple-watch-se-3",
                name="Apple Watch SE 3 40MM",
                category="Novo lacrado",
                price_brl=2000.0,
                source="google_sheets",
                condition="novo lacrado",
                search_text="apple watch se 3 40mm novo lacrado",
            ),
            InventoryItem(
                external_id="sheet:macbook-air",
                name="MacBook Air",
                category="Novo lacrado",
                price_brl=7000.0,
                source="google_sheets",
                condition="novo lacrado",
                search_text="macbook air novo lacrado",
            ),
            InventoryItem(
                external_id="sheet:ipad",
                name="iPad 11",
                category="Novo lacrado",
                price_brl=3500.0,
                source="google_sheets",
                condition="novo lacrado",
                search_text="ipad 11 novo lacrado",
            ),
        ]
    )
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=sealed,
    )
    cache.items = [
        InventoryItem(
            external_id="mp:iphone-17-pro-max",
            name="iPhone 17 Pro Max",
            category="Celular",
            capacity="256 GB",
            color="PRATEADO",
            price_brl=7460.0,
            quantity=1,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="LACRADO",
            search_text="iphone 17 pro max 256 gb prateado celular lacrado",
        ),
        InventoryItem(
            external_id="mp:airpods-pro-3",
            name="AirPods Pro 3",
            category="Celular",
            price_brl=1800.0,
            quantity=1,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="LACRADO",
            search_text="airpods pro 3 celular lacrado",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(query)

    assert decision.handoff is False
    assert "Lacrados disponíveis para pronta entrega" in decision.reply
    assert "Novos lacrados por encomenda" in decision.reply
    assert "iPhone 17 Pro Max" in decision.reply
    assert "iPhone 17" in decision.reply
    for excluded_family in ("AirPods", "Apple Watch", "MacBook", "iPad"):
        assert excluded_family not in decision.reply


@pytest.mark.asyncio
async def test_explicit_iphone_sealed_list_excludes_seminew_section(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items.append(
        InventoryItem(
            external_id="mp:iphone-17-pro-max",
            name="iPhone 17 Pro Max",
            category="Celular",
            capacity="256 GB",
            color="PRATEADO",
            price_brl=7460.0,
            quantity=1,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="LACRADO",
            search_text="iphone 17 pro max 256 gb prateado celular lacrado",
        )
    )
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond("Gostaria de saber quais iphone lacrado vc tem e os valores?")

    assert decision.handoff is False
    assert decision.product_references == []
    assert "Seminovos disponíveis para venda" not in decision.reply
    assert "SEMINOVO" not in decision.reply.upper()
    assert "iPhone 15" not in decision.reply
    assert "Lacrados disponíveis para pronta entrega" in decision.reply
    assert "iPhone 17 Pro Max" in decision.reply
    assert "Novos lacrados por encomenda" in decision.reply
    assert "iPhone 16" in decision.reply


@pytest.mark.asyncio
async def test_photo_request_returns_only_approved_product_urls(tmp_path):
    cache, settings = build_cache(tmp_path, photos=True)
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond("Pode me mandar a foto do iPhone 15?")

    assert decision.handoff is False
    assert decision.image_urls == ["https://photos.example/iphone-15.jpg"]
    assert "fotos do iPhone 15" in decision.reply


@pytest.mark.parametrize(
    ("text", "requested_count"),
    [
        (
            "Pode me mandar as fotos do iPhone 15 128 GB e simular em 12x?",
            12,
        ),
        (
            "Pode me mandar as fotos do iPhone 15 128 GB e simular o parcelamento?",
            None,
        ),
    ],
)
async def test_photo_request_also_returns_requested_installment_simulation(
    tmp_path,
    text,
    requested_count,
):
    cache, settings = build_cache(tmp_path, photos=True)
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(text)

    assert decision.handoff is False
    assert decision.image_urls == ["https://photos.example/iphone-15.jpg"]
    assert "Parcelamento do iPhone 15" in decision.reply
    assert "1x de" in decision.reply
    assert "18x de" in decision.reply
    if requested_count is not None:
        assert f"{requested_count}x de" in decision.reply


@pytest.mark.asyncio
async def test_photo_request_for_model_listed_in_prior_availability_reply(tmp_path):
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "iphone-13-photo.json",
    )
    cache.items = [
        InventoryItem(
            external_id="mp:iphone-13-128",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            color="MEIA NOITE",
            price_brl=1810.0,
            quantity=1,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="SEMINOVO",
            battery_health=93,
            photo_urls=["https://photos.example/iphone-13-meia-noite-128.jpg"],
            search_text="iphone 13 meia noite 128 gb celular seminovo bateria 93",
        )
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "Vcs tem o iPhone 14"},
        {
            "role": "assistant",
            "content": (
                "No momento, não localizei esse produto seminovo disponível no sistema. "
                "Algum outro modelo também interessaria? Segue a lista completa: "
                "IPHONE 13 — MEIA NOITE — 128GB — SEMINOVO — R$ 1.810,00 | Bat: 93%"
            ),
        },
    ]

    decision = await agent.respond("Vcs tem foto desse 13", history=history)

    assert decision.handoff is False
    assert decision.product_references == ["mp:iphone-13-128"]
    assert decision.image_urls == [
        "https://photos.example/iphone-13-meia-noite-128.jpg"
    ]
    assert "iPhone 13" in decision.reply

    stock_decision = await agent.respond("Vcs tem o iPhone 14 seminovo?")

    assert stock_decision.image_urls == []
    assert "não localizei" in stock_decision.reply.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "availability_question",
        [
            "Tem disponibilidade desse aparelho?",
            "Esse está disponível?",
            "Ainda está disponível ?",
        ],
)
async def test_image_stock_lookup_preserves_model_and_capacity(
    tmp_path,
    availability_question,
):
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "iphone-13-pro-image-availability.json",
    )
    cache.items = [
        InventoryItem(
            external_id=f"iphone-13-pro-{capacity}",
            name="iPhone 13 Pro",
            category="Celular",
            capacity=f"{capacity} GB",
            price_brl=3100 if capacity == 128 else 3500,
            quantity=1,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="SEMINOVO",
            search_text=f"iphone 13 pro {capacity} gb seminovo disponível para venda",
        )
        for capacity in (128, 256)
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        availability_question,
        image_description=(
            "Descrição visual da imagem recebida: iPhone 13 Pro com capacidade de 256 GB."
        ),
    )

    assert decision.handoff is False
    assert decision.product_references == ["iphone-13-pro-256"]
    assert "256 GB" in decision.reply
    assert "128 GB" not in decision.reply


@pytest.mark.asyncio
async def test_image_stock_lookup_reports_requested_capacity_unavailable(tmp_path):
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "iphone-13-pro-capacity-unavailable.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-13-pro-128",
            name="iPhone 13 Pro",
            category="Celular",
            capacity="128 GB",
            price_brl=3100,
            quantity=1,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="SEMINOVO",
            search_text="iphone 13 pro 128 gb seminovo disponível para venda",
        )
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Tem disponibilidade desse aparelho?",
        image_description=(
            "Descrição visual da imagem recebida: iPhone 13 Pro com capacidade de 256 GB."
        ),
    )

    assert decision.handoff is False
    assert "não localizei" in decision.reply.lower()
    assert not decision.reply.lower().startswith("sim")


@pytest.mark.asyncio
async def test_image_stock_lookup_preserves_requested_color(tmp_path):
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "iphone-13-pro-color-unavailable.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-13-pro-256-preto",
            name="iPhone 13 Pro",
            category="Celular",
            capacity="256 GB",
            color="PRETO",
            price_brl=3500,
            quantity=0,
            availability="Indisponível",
            source="mercado_phone",
            condition="SEMINOVO",
            search_text="iphone 13 pro 256 gb preto seminovo indisponível",
        ),
        InventoryItem(
            external_id="iphone-13-pro-256-prateado",
            name="iPhone 13 Pro",
            category="Celular",
            capacity="256 GB",
            color="PRATEADO",
            price_brl=3500,
            quantity=1,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="SEMINOVO",
            search_text="iphone 13 pro 256 gb prateado seminovo disponível para venda",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Esse está disponível?",
        image_description=(
            "Descrição visual da imagem recebida: iPhone 13 Pro 256 GB preto."
        ),
    )

    assert decision.handoff is False
    assert "preto" in decision.reply.lower()
    assert "não está disponível" in decision.reply.lower()
    assert "prateado" in decision.reply.lower()


@pytest.mark.asyncio
async def test_image_does_not_override_general_stock_list_request(tmp_path):
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "general-stock-list-with-image.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-13-pro-256",
            name="iPhone 13 Pro",
            category="Celular",
            capacity="256 GB",
            price_brl=3500,
            quantity=1,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="SEMINOVO",
            search_text="iphone 13 pro 256 gb seminovo disponível para venda",
        ),
        InventoryItem(
            external_id="iphone-15-128",
            name="iPhone 15",
            category="Celular",
            capacity="128 GB",
            price_brl=3900,
            quantity=1,
            availability="Disponível para venda",
            source="mercado_phone",
            condition="SEMINOVO",
            search_text="iphone 15 128 gb seminovo disponível para venda",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Quais modelos vocês têm em estoque?",
        image_description=(
            "Descrição visual da imagem recebida: iPhone 13 Pro 256 GB."
        ),
    )

    assert decision.handoff is False
    assert "iPhone 13 Pro" in decision.reply
    assert "iPhone 15" in decision.reply


@pytest.mark.asyncio
async def test_unidentified_image_stock_query_asks_for_model_without_handoff(tmp_path):
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "unidentified-image-availability.json",
    )
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Tem disponibilidade desse aparelho?",
        image_description=(
            "Descrição visual da imagem recebida: celular escuro sem marca ou modelo legível."
        ),
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert "modelo" in decision.reply.lower()
    assert "capacidade" in decision.reply.lower()


def test_generic_apple_buyback_question_uses_the_evaluation_flow():
    assert is_trade_in_request("Vocês compram algum produto Apple?") is True
    assert is_trade_in_request("A loja compra celular usado?") is True
    assert is_trade_in_request("Vocês compram celulares usados?") is True


@pytest.mark.asyncio
async def test_zapi_send_image_uses_send_image_endpoint():
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, json={"messageId": "image-1"})

    settings = Settings(
        outbound_mode="live",
        zapi_instance_id="instance-test",
        zapi_token="token-test",
        zapi_client_token="client-test",
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    zapi = ZapiClient(settings, client=client)
    try:
        result = await zapi.send_image(
            "5511999999999",
            "https://photos.example/iphone-15.jpg",
            caption="iPhone 15",
            reply_to="incoming-1",
        )
    finally:
        await client.aclose()

    assert result.sent is True
    assert result.provider_message_id == "image-1"
    assert str(captured["url"]).endswith("/send-image")
    assert captured["json"] == {
        "phone": "5511999999999",
        "image": "https://photos.example/iphone-15.jpg",
        "caption": "iPhone 15",
        "messageId": "incoming-1",
    }

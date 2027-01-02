from __future__ import annotations

import time

import pytest

from app.adapters.catalog_cache import StoreCatalogCache, _requested_battery_health
from app.agent import (
    AgentService,
    _extract_installment_budget,
    _installment_context_query,
    _selected_installment_offer_context,
)
from app.config import Settings
from app.faq import FAQStore
from app.schemas import InventoryItem


class FakeMercadoClient:
    async def fetch_all_inventory(self):
        return []


class FakeSealedCache:
    def __init__(self):
        self.items = [
            InventoryItem(
                external_id="sheet:e",
                name="iPhone 17 E",
                capacity="256 GB",
                price_brl=4600.0,
                condition="novo lacrado",
                source="google_sheets",
                search_text="iphone 17 e 256 gb novo lacrado",
            ),
            InventoryItem(
                external_id="sheet:air",
                name="iPhone 17 Air",
                capacity="256 GB",
                price_brl=5700.0,
                condition="novo lacrado",
                source="google_sheets",
                search_text="iphone 17 air 256 gb novo lacrado",
            ),
            InventoryItem(
                external_id="sheet:base",
                name="iPhone 17",
                capacity="256 GB",
                price_brl=5700.0,
                condition="novo lacrado",
                source="google_sheets",
                search_text="iphone 17 256 gb novo lacrado",
            ),
            InventoryItem(
                external_id="sheet:pro",
                name="iPhone 17 Pro",
                capacity="256 GB",
                price_brl=6800.0,
                condition="novo lacrado",
                source="google_sheets",
                search_text="iphone 17 pro 256 gb novo lacrado",
            ),
        ]

    async def search(self, query: str, limit: int = 5):
        return self.items[:limit]

    async def get(self, product_id: str):
        return next((item for item in self.items if item.external_id == product_id), None)


def build_cache(tmp_path):
    settings = Settings(
        google_sheets_enabled=True,
        mercado_cache_ttl_seconds=60,
        faq_path=str(tmp_path / "faq.yaml"),
    )
    cache = StoreCatalogCache(
        FakeMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=FakeSealedCache(),
    )
    cache.last_refresh = time.time()
    return cache, settings


@pytest.mark.asyncio
async def test_payment_followups_after_mixed_iphone_offer_and_model_change(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id=product_id, name=name, category="Celular", capacity=capacity,
            color=color, condition="seminovo", availability="Disponível", quantity=1,
            price_brl=price, battery_health=battery, source="mercado_phone",
            search_text=f"{name} {color} {capacity} seminovo",
            photo_urls=["https://example.com/iphone15.jpg"] if product_id == "15-azul" else [],
        )
        for product_id, name, capacity, color, price, battery in [
            ("16-preto", "IPHONE 16", "128 GB", "Preto", 3700, 88),
            ("16-branco", "IPHONE 16", "512 GB", "Branco", 4220, 91),
            ("15-azul", "IPHONE 15", "128 GB", "Azul", 2930, 94),
        ]
    ]
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:16", name="iPhone 16", capacity="128 GB",
            price_brl=5000, condition="novo lacrado", source="google_sheets",
            color="Azul Ultramarino | Verde-acinzentado | Rosa | Branco | Preto",
        ),
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = []

    async def turn(text):
        decision = await agent.respond(text, history=history[-12:])
        history.extend([
            {"role": "user", "content": text},
            {"role": "assistant", "content": decision.reply},
        ])
        return decision

    offer = await turn("Oie tudo bem queria saber se vc tem o iPhone 16")
    assert "SEMINOVO" in offer.reply and "Azul Ultramarino" in offer.reply
    installment = await turn("Faz em quantas vezes\nO novo azul")
    assert "na cor azul por encomenda, com prazo de 1 semana" in installment.reply
    assert "Preço à vista: R$ 5.000,00" in installment.reply
    assert [line.split("x de")[0] for line in installment.reply.splitlines() if "x de R$" in line] == [
        str(count) for count in range(1, 19)
    ]
    assert "512" not in installment.reply

    original_sealed = cache.sealed_cache.items[0]
    cache.sealed_cache.items[0] = original_sealed.model_copy(update={"color": "Preto"})
    unavailable = await agent.respond("Faz em quantas vezes\nO novo azul", history=history[:2])
    assert "Não localizei" in unavailable.reply
    assert "18x de" not in unavailable.reply
    cache.sealed_cache.items[0] = original_sealed

    history.extend([
        {"role": "user", "content": "O iPhone 16 branco"},
        {"role": "assistant", "content": installment.reply.replace("cor azul", "cor branca")},
        {"role": "user", "content": "Tendi"},
        {"role": "assistant", "content": "Isso 😊 Se tiver qualquer dúvida, estou à disposição!"},
    ])
    for message in (
        "É pq não tenho carro de crédito nesse valor",
        "É pq não tenho cartão de crédito nesse valor no celular",
    ):
        objection = await turn(message)
        assert "entrada no Pix" in objection.reply
        assert "dividir o pagamento entre cartões" in objection.reply
        assert "Encontrei" not in objection.reply

    iphone15 = await turn("E vc tem o iPhone 15")
    assert "Azul" in iphone15.reply and "R$ 2.930,00" in iphone15.reply
    assert "branco" not in iphone15.reply.lower()
    photo = await turn("Tem foto")
    assert photo.product_references == ["15-azul"]
    assert photo.image_urls == ["https://example.com/iphone15.jpg"]
    history.extend([
        {"role": "user", "content": "Quantos que tá ele"},
        {"role": "assistant", "content": "Esse iPhone 15 seminovo, azul, 128 GB está por R$ 2.930,00 😊"},
    ])
    pix = await turn("Faz pagando por mês no pix todo dia 15")
    assert "O Pix é à vista" in pix.reply
    assert "18x" in pix.reply
    assert not pix.image_urls and not pix.product_references
    seller = await turn("Quero conversar com o vendedor")
    assert seller.handoff and not seller.image_urls


@pytest.mark.parametrize("catalog_note", ["", "\nEncontrei no catálogo apenas em 18x."])
@pytest.mark.asyncio
async def test_send_installment_simulation_for_sealed_iphone_in_fewer_payments(
    tmp_path, catalog_note
):
    cache, settings = build_cache(tmp_path)
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:pro-max",
            name="iPhone 17 Pro Max",
            capacity="256 GB",
            price_brl=8000,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 17 pro max 256 gb novo lacrado",
        )
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    decision = await agent.respond(
        "Oiii, tudo bem?\n"
        "Poderia me enviar a simulação do parcelado do 17 pro max lacrado em menos vezes, "
        f"por gentileza?{catalog_note}"
    )

    assert "Parcelamento do iPhone 17 Pro Max 256 GB" in decision.reply
    assert "Preço à vista: R$ 8.000,00" in decision.reply
    assert all(f"\n{count}x de R$" in decision.reply for count in range(1, 19))
    assert "bairro ou CEP" not in decision.reply


@pytest.mark.asyncio
async def test_installments_for_two_quoted_iphones_at_same_price(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id=f"{model}-{capacity}",
            name=model,
            category="Celular",
            capacity=f"{capacity} GB",
            price_brl=price,
            condition="seminovo",
            availability="Disponível para venda",
            quantity=1,
            battery_health=battery,
            color=color,
            search_text=f"{model} {capacity} GB {color} seminovo",
        )
        for model, capacity, price, battery, color in (
            ("iPhone 14", 256, 2250, 92, "vermelho"),
            ("iPhone 14 Plus", 128, 2250, 95, "meia-noite"),
            ("iPhone 14 Plus", 256, 2200, 81, "meia-noite"),
            ("iPhone 14 Plus", 512, 2460, 95, "meia-noite"),
        )
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {
            "role": "assistant",
            "content": (
                "Temos seminovos disponíveis:\n"
                "• iPhone 14 256GB vermelho, bateria 92%: R$ 2.250\n"
                "• iPhone 14 Plus 128GB meia-noite, bateria 95%: R$ 2.250\n"
                "• iPhone 14 Plus 256GB meia-noite, bateria 81%: R$ 2.200\n"
                "• iPhone 14 Plus 512GB meia-noite, bateria 95%: R$ 2.460"
            ),
        }
    ]
    request = "Consegue simular pra mim quanto ficaria esses de 2.250 em ate 10x"
    first = await agent.respond(request, history=history)
    assert "iPhone 14 256GB" in first.reply
    assert "iPhone 14 Plus 128GB" in first.reply
    assert first.reply.count("10x de R$") == 1
    assert "18x de R$" in first.reply
    assert "512GB" not in first.reply
    history.extend(
        [{"role": "user", "content": request}, {"role": "assistant", "content": first.reply}]
    )

    undecided = await agent.respond("Ainda estou na dúvida de qual dele", history=history)
    assert "iPhone 14 256GB" in undecided.reply
    assert "iPhone 14 Plus 128GB" in undecided.reply
    assert "10x de R$" not in undecided.reply

    plus = await agent.respond("Tem como manda o do plus 128 tbem", history=history)
    assert "iPhone 14 Plus 128GB" in plus.reply
    assert "iPhone 14 256GB" not in plus.reply
    assert "10x de R$" in plus.reply
    assert "18x de R$" in plus.reply


@pytest.mark.parametrize(
    "request_text",
    [
        "Se eu pegar o 13 pro max, em 18x, você já conseguiria simular os juros?",
        "Gostaria de simular o 13 pro max de 1T, que está 3.550, em 18x",
        "O 13 que vc me mandou aqui",
    ],
)
@pytest.mark.asyncio
async def test_explicit_simulation_selects_quoted_iphone_and_requested_count(tmp_path, request_text):
    cache, settings = build_cache(tmp_path)
    cache.sealed_cache.items = []
    cache.items = [
        InventoryItem(
            external_id=f"iphone-13-pro-max-{capacity}",
            name="iPhone 13 Pro Max",
            category="Celular",
            capacity=capacity,
            battery_health=battery,
            price_brl=price,
            condition="seminovo",
            availability="Disponível para venda",
            quantity=1,
            source="mercado_phone",
            search_text=f"iphone 13 pro max {capacity} seminovo",
        )
        for capacity, price, battery in (("128 GB", 3140, 91), ("1 TB", 3550, 100))
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "Podem ser outros modelos, além do 14"},
        {
            "role": "assistant",
            "content": (
                "Encontrei estas opções seminovas:\n"
                "• iPhone 13 Pro Max — 1 TB, bateria 100% — R$ 3.550\n"
                "• iPhone 16 Pro Max — 1 TB, bateria 92% — R$ 6.160\n"
                "• iPhone 17 — 256 GB, bateria 100% — R$ 5.650"
            ),
        },
    ]
    if request_text.startswith("O 13"):
        history.extend([
            {
                "role": "user",
                "content": "Gostaria de simular o 13 pro max de 1T, que está 3.550, em 18x",
            },
            {"role": "assistant", "content": "Não localizei esse produto seminovo."},
        ])
    decision = await agent.respond(request_text, history=history)

    assert "Preço à vista: R$ 3.550,00" in decision.reply
    assert "18x de R$ 244,09 (total R$ 4.393,56)" in decision.reply
    assert "\n1x de" in decision.reply
    if "juros" in request_text:
        assert "R$ 843,56" not in decision.reply


@pytest.mark.asyncio
async def test_interest_question_uses_product_in_attached_quote(tmp_path):
    cache, settings = build_cache(tmp_path)
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Boa noite, tudo bem? Gostaria de mais informações sobre o financiamento. Teria juros?",
        image_description="Anúncio do iPhone 14 Pro 1 TB por R$ 4.190 à vista ou em 18x no cartão.",
    )

    assert "juros da máquina" in decision.reply
    assert "18x" in decision.reply
    assert "Qual modelo" not in decision.reply


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Queria um iPhone de uma parcela de até uns 12x 230", (12, 230.0)),
        ("12x de R$ 230,00", (12, 230.0)),
        ("12 parcelas de até R$ 230,00", (12, 230.0)),
        ("parcela de até R$ 230 em 12x", (12, 230.0)),
        ("Simula o iPhone em 12x", None),
    ],
)
def test_installment_budget_parser_extracts_monthly_ceiling(text, expected):
    assert _extract_installment_budget(text) == expected


def test_installment_budget_parser_uses_latest_revised_ceiling():
    text = (
        "Queria um iPhone de uma parcela de até uns 12x 230. "
        "Pode ser até 12x de R$ 300,00."
    )

    assert _extract_installment_budget(text) == (12, 300.0)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("iPhone 16 Pro Max 91 de bateria", 91.0),
        ("iPhone 16 Pro Max com bateria de 91%", 91.0),
        ("O de 91 a saúde da bateria", 91.0),
        ("91 de bateria, depois 89% de bateria", 89.0),
    ],
)
def test_requested_battery_health_accepts_customer_word_order(text, expected):
    assert _requested_battery_health(text) == expected


@pytest.mark.asyncio
async def test_battery_choice_after_installment_offer_simulates_selected_iphone14(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id=f"iphone-14-128-battery-{battery}",
            name="iPhone 14",
            category="Celular",
            capacity="128 GB",
            color="AZUL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=1870,
            battery_health=battery,
            search_text=f"iphone 14 azul 128 gb seminovo bateria {battery}",
        )
        for battery in (90, 91)
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    offer = (
        "O iPhone 14 seminovo de 128 GB está por R$ 1.870. Temos duas unidades, "
        "uma com 90% e outra com 91% de saúde da bateria. Qual delas você quer "
        "que eu use para simular as parcelas?"
    )

    decision = await agent.respond(
        "O de 91 a saúde da bateria",
        history=[
            {"role": "user", "content": "Em quantas vezes vc faz o iPhone 14"},
            {"role": "assistant", "content": offer},
        ],
    )

    assert decision.handoff is False
    assert "parcelamento do iphone 14 128 gb" in decision.reply.lower()
    assert "preço à vista: r$ 1.870,00" in decision.reply.lower()
    assert "qual delas você quer simular" not in decision.reply.lower()
    assert "iphone 91" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_price_choice_after_installment_offer_simulates_selected_unit(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id=f"iphone-15-128-{price}",
            name="iPhone 15",
            category="Celular",
            capacity="128 GB",
            color="AZUL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=price,
            search_text="iphone 15 azul 128 gb seminovo",
        )
        for price in (2640.0, 2530.0)
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    offer = (
        "Encontrei estas opções seminovas:\n"
        "iPhone 16 Plus 128GB rosa — R$ 3.750 à vista\n"
        "1x de R$ 3.945,29; 2x de R$ 1.986,65; 3x de R$ 1.340,63\n"
        "Para o iPhone 15 128GB azul, aparecem duas unidades seminovas com os "
        "mesmos detalhes cadastrados, mas preços diferentes: R$ 2.640 e "
        "R$ 2.530 à vista. Qual delas você quer que eu simule?"
    )

    decision = await agent.respond(
        "Pode ser o de 2.530",
        history=[
            {
                "role": "user",
                "content": "Quanto fica parcelado o iPhone 16 Plus e o iPhone 15?",
            },
            {"role": "assistant", "content": offer},
        ],
    )

    assert decision.handoff is False
    assert "parcelamento do iphone 15 128 gb" in decision.reply.lower()
    assert "preço à vista: r$ 2.530,00" in decision.reply.lower()
    assert "r$ 2.640,00" not in decision.reply.lower()
    assert "iphone 16 plus" not in decision.reply.lower()
    assert "qual delas você quer" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_photo_request_for_selected_price_stays_in_photo_flow(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id=f"iphone-15-128-{price}",
            name="iPhone 15",
            category="Celular",
            capacity="128 GB",
            color="AZUL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=price,
            photo_urls=[f"https://photos.example/iphone-15-{int(price)}.jpg"],
            search_text="iphone 15 azul 128 gb seminovo",
        )
        for price in (2640.0, 2530.0)
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    offer = (
        "Para o iPhone 15 128GB azul, há duas unidades seminovas com preços "
        "diferentes: R$ 2.640 e R$ 2.530. Qual delas você quer que eu simule?"
    )

    decision = await agent.respond(
        "Me manda foto do de 2.530",
        history=[
            {"role": "user", "content": "Quanto fica parcelado o iPhone 15?"},
            {"role": "assistant", "content": offer},
        ],
    )

    assert decision.handoff is False
    assert decision.image_urls == ["https://photos.example/iphone-15-2530.jpg"]
    assert "r$ 2.530,00" not in decision.reply.lower()
    assert "simulação de parcelamento" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_options_followup_filters_models_by_the_requested_monthly_installment(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-13-under-payment-limit",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2300,
            battery_health=88,
            search_text="iphone 13 128 gb celular seminovo disponível para venda",
        ),
        InventoryItem(
            external_id="iphone-14-over-payment-limit",
            name="iPhone 14",
            category="Celular",
            capacity="128 GB",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2400,
            battery_health=90,
            search_text="iphone 14 128 gb celular seminovo disponível para venda",
        ),
        InventoryItem(
            external_id="iphone-16-over-payment-limit",
            name="iPhone 16",
            category="Novo lacrado",
            capacity="128 GB",
            condition="novo lacrado",
            source="google_sheets",
            price_brl=4900,
            search_text="iphone 16 128 gb novo lacrado",
        ),
        InventoryItem(
            external_id="iphone-18-pro-max-512-over-payment-limit",
            name="iPhone 18 Pro Max",
            category="Novo lacrado",
            capacity="512 GB",
            condition="novo lacrado",
            source="google_sheets",
            price_brl=11600,
            search_text="iphone 18 pro max 512 gb novo lacrado",
        ),
        InventoryItem(
            external_id="iphone-18-pro-max-256-over-payment-limit",
            name="iPhone 18 Pro Max",
            category="Novo lacrado",
            capacity="256 GB",
            condition="novo lacrado",
            source="google_sheets",
            price_brl=10300,
            search_text="iphone 18 pro max 256 gb novo lacrado",
        ),
    ]
    cache.sealed_cache.items = []
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Qual opção vcs teriam?",
        history=[
            {
                "role": "assistant",
                "content": (
                    "Sim, temos loja física. Posso marcar uma visita para hoje? "
                    "Qual horário fica melhor para você?"
                ),
            },
            {
                "role": "user",
                "content": "Queria um iPhone de uma parcela de até uns 12x 230",
            },
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == ["iphone-13-under-payment-limit"]
    assert "iPhone 13" in decision.reply
    assert "12x de R$ 223,00" in decision.reply
    assert "iPhone 14" not in decision.reply
    assert "iPhone 16" not in decision.reply
    assert "iPhone 18 Pro Max" not in decision.reply


@pytest.mark.asyncio
async def test_revised_monthly_ceiling_uses_the_latest_followup_amount(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-13-under-original-limit",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2300,
            battery_health=88,
            search_text="iphone 13 128 gb celular seminovo disponível para venda",
        ),
        InventoryItem(
            external_id="iphone-14-under-revised-limit",
            name="iPhone 14",
            category="Celular",
            capacity="128 GB",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2400,
            battery_health=90,
            search_text="iphone 14 128 gb celular seminovo disponível para venda",
        ),
    ]
    cache.sealed_cache.items = []
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Pode ser até 12x de R$ 300,00. Quais opções vocês teriam?",
        history=[
            {
                "role": "user",
                "content": "Queria um iPhone de uma parcela de até uns 12x 230",
            }
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == [
        "iphone-13-under-original-limit",
        "iphone-14-under-revised-limit",
    ]
    assert "12x de R$ 232,69" in decision.reply


@pytest.mark.asyncio
async def test_installment_options_keep_requested_color_and_battery_health(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-13-blue-90",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            color="AZUL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2600,
            battery_health=90,
            search_text="iphone 13 azul 128 gb celular seminovo disponível para venda",
        ),
        InventoryItem(
            external_id="iphone-13-red-90",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            color="VERMELHO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2600,
            battery_health=90,
            search_text="iphone 13 vermelho 128 gb celular seminovo disponível para venda",
        ),
        InventoryItem(
            external_id="iphone-13-blue-88",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            color="AZUL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2600,
            battery_health=88,
            search_text="iphone 13 azul 128 gb celular seminovo disponível para venda",
        ),
    ]
    cache.sealed_cache.items = []
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Quero um iPhone 13 azul, bateria 90%, até 12x de R$ 300. Quais opções?"
    )

    assert decision.handoff is False
    assert decision.product_references == ["iphone-13-blue-90"]
    assert "AZUL" in decision.reply
    assert "90%" in decision.reply
    assert "VERMELHO" not in decision.reply
    assert "88%" not in decision.reply


@pytest.mark.asyncio
async def test_monthly_budget_without_matching_devices_does_not_show_expensive_options(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-16-over-payment-limit",
            name="iPhone 16",
            category="Novo lacrado",
            capacity="128 GB",
            condition="novo lacrado",
            source="google_sheets",
            price_brl=4900,
            search_text="iphone 16 128 gb novo lacrado",
        )
    ]
    cache.sealed_cache.items = []
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Qual opção vcs teriam?",
        history=[
            {
                "role": "user",
                "content": "Queria um iPhone de uma parcela de até uns 12x 230",
            }
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert "Não encontrei aparelhos" in decision.reply
    assert "12x de até R$ 230,00" in decision.reply
    assert "iPhone 16" not in decision.reply


@pytest.mark.asyncio
async def test_normal_model_is_preferred_for_installment_lookup(tmp_path):
    cache, _settings = build_cache(tmp_path)

    result = await cache.simulate_all_installments("iPhone 17 normal 256 GB")

    assert result["encontrado"] is True
    assert result["nome"] == "iPhone 17"
    assert len(result["parcelas"]) == 18


@pytest.mark.asyncio
async def test_contextual_installment_question_returns_full_table(tmp_path):
    cache, settings = build_cache(tmp_path)
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "preço, quanto fica parcelado?",
        history=[
            {
                "role": "assistant",
                "content": "O iPhone 17 normal 256 GB novo lacrado está disponível. O valor é R$ 5.700.",
            }
        ],
    )

    assert decision.handoff is False
    assert "1x de" in decision.reply
    assert "18x de" in decision.reply
    assert "em quantas vezes" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_general_installment_question_after_multi_model_list_answers_payment_policy(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-14-pro-128-black-used",
            name="iPhone 14 Pro",
            category="Celular",
            capacity="128GB",
            color="PRETO ESPACIAL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2910.0,
            battery_health=92,
            search_text="iphone 14 pro preto espacial 128 gb seminovo bateria 92",
        ),
        InventoryItem(
            external_id="iphone-14-pro-256-black-used",
            name="iPhone 14 Pro",
            category="Celular",
            capacity="256GB",
            color="PRETO ESPACIAL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3080.0,
            battery_health=84,
            search_text="iphone 14 pro preto espacial 256 gb seminovo bateria 84",
        ),
    ]
    cache.sealed_cache.items = []
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "e como funciona o parcelamento? da pra parcelar em quantas vezes?",
        history=[
            {
                "role": "user",
                "content": "queria mais informações sobre os iphones disponíveis 14 normal 14 pro e 15",
            },
            {
                "role": "assistant",
                "content": (
                    "Boa noite! 😊 Entre esses modelos, temos disponíveis:\n"
                    "📱 iPhone 14 Pro seminovo, preto espacial, 128GB — bateria 92% — R$ 2.910\n"
                    "📱 iPhone 14 Pro seminovo, preto espacial, 256GB — bateria 84% — R$ 3.080\n"
                    "No momento, não encontrei iPhone 14 normal nem iPhone 15 disponíveis no catálogo. "
                    "Se quiser, também posso te passar opções de modelos próximos."
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert "em até 18 vezes" in decision.reply
    assert "máquina física" in decision.reply
    assert "variáveis conforme" in decision.reply
    assert "Lista completa de produtos" not in decision.reply
    assert "AirPods" not in decision.reply


@pytest.mark.asyncio
async def test_installment_question_after_specific_ipad_offer_returns_table(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = []
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:ipad-11-128",
            name="iPad 11 A16",
            capacity="128 GB",
            price_brl=3100.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="ipad 11 a16 128 gb novo lacrado",
        )
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Vocês parcelam em quantas vezes?",
        history=[
            {
                "role": "assistant",
                "content": "iPad 11 A16 128 GB novo lacrado por R$ 3.100,00.",
            }
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPad 11 A16 128 GB" in decision.reply
    assert "Preço à vista: R$ 3.100,00" in decision.reply
    assert "1x de" in decision.reply
    assert "18x de" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "with_entry"),
    [
        ("como funciona as parcelas", False),
        ("como funcionam as parcelas com entrada de R$ 1.000?", True),
    ],
)
async def test_installment_simulation_after_selecting_ipad_seminovo_uses_selected_offer(
    tmp_path,
    question,
    with_entry,
):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="ipad-11-128-seminovo",
            name="iPad 11",
            category="Celular",
            capacity="128 GB",
            color="PRATEADO",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=2420.0,
            battery_health=100,
            search_text="ipad 11 prateado 128 gb seminovo com garantia apple",
        ),
    ]
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:ipad-11-128",
            name="iPad 11",
            capacity="128 GB",
            price_brl=3100.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="ipad 11 128 gb novo lacrado",
        ),
        InventoryItem(
            external_id="sheet:ipad-air-m4-128",
            name='iPad Air 2026 11" M4',
            capacity="128 GB",
            price_brl=4800.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text='ipad air 2026 11 m4 128 gb novo lacrado',
        ),
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        question,
        history=[
            {"role": "user", "content": "quero saber sobre ipad"},
            {
                "role": "assistant",
                "content": (
                    "Temos estas opções de iPad: iPad 11 seminovo, 128 GB, prateado, "
                    "bateria 100%: R$ 2.420; iPad 11 novo lacrado, 128 GB: R$ 3.100; "
                    "iPad Air 2026 11\" M4 novo lacrado, 128 GB: R$ 4.800."
                ),
            },
            {"role": "user", "content": "queria saber sobre o semi novo"},
            {
                "role": "assistant",
                "content": (
                    "Encontrei estas opções de iPad 11 disponíveis: IPAD 11 — PRATEADO — "
                    "128GB — SEMINOVO COM GARANTIA APPLE — R$ 2.420,00 | Bat: 100%. "
                    "Não localizei opção seminova disponível para iPad Air."
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPad 11 128 GB" in decision.reply
    if with_entry:
        assert "Preço total: R$ 2.420,00" in decision.reply
        assert "Entrada à vista: R$ 1.000,00" in decision.reply
        assert "Saldo restante para parcelar: R$ 1.420,00" in decision.reply
    else:
        assert "Preço à vista: R$ 2.420,00" in decision.reply
    assert "1x de" in decision.reply
    assert "18x de" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "question",
    [
        "Vocês parcelam em quantas vezes?",
        "como funciona as parcelas",
        "como funcionam as parcelas?",
        "como funcionam as parcelas de vocês?",
    ],
)
async def test_general_installment_question_after_multi_ipad_offer_answers_payment_policy(tmp_path, question):
    cache, settings = build_cache(tmp_path)
    cache.items = []
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:ipad-10-128",
            name="iPad 10",
            capacity="128 GB",
            price_brl=2700.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="ipad 10 128 gb novo lacrado",
        ),
        InventoryItem(
            external_id="sheet:ipad-11-128",
            name="iPad 11 A16",
            capacity="128 GB",
            price_brl=3100.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="ipad 11 a16 128 gb novo lacrado",
        ),
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        question,
        history=[
            {
                "role": "assistant",
                "content": (
                    "Temos iPad 10 128 GB por R$ 2.700,00 e iPad 11 A16 128 GB "
                    "por R$ 3.100,00."
                ),
            }
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert "em até 18 vezes" in decision.reply
    assert "Parcelamento do iPad" not in decision.reply
    assert "Não localizei esse produto" not in decision.reply


@pytest.mark.asyncio
async def test_installment_policy_keeps_available_offer_after_unavailable_clause(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = []
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:ipad-11-128",
            name="iPad 11",
            capacity="128 GB",
            price_brl=3100.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="ipad 11 128 gb novo lacrado",
        ),
        InventoryItem(
            external_id="sheet:ipad-air-m4-128",
            name='iPad Air 2026 11" M4',
            capacity="128 GB",
            price_brl=4800.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text='ipad air 2026 11 m4 128 gb novo lacrado',
        ),
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Vocês parcelam em quantas vezes?",
        history=[
            {
                "role": "assistant",
                "content": (
                    "iPad 11 128 GB por R$ 3.100,00. Não localizei iPad Air seminovo; "
                    "mas temos iPad Air 2026 11\" M4 lacrado por R$ 4.800,00."
                ),
            }
        ],
    )

    assert decision.handoff is False
    assert "em até 18 vezes" in decision.reply
    assert "máquina física" in decision.reply
    assert "Parcelamento do iPad" not in decision.reply


@pytest.mark.asyncio
async def test_installment_context_ignores_semicolon_linked_unavailable_products(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = []
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:ipad-11-128",
            name="iPad 11",
            capacity="128 GB",
            price_brl=3100.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="ipad 11 128 gb novo lacrado",
        ),
        InventoryItem(
            external_id="sheet:ipad-10-128",
            name="iPad 10",
            capacity="128 GB",
            price_brl=2700.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="ipad 10 128 gb novo lacrado",
        ),
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "como funcionam as parcelas de vocês?",
        history=[
            {
                "role": "assistant",
                "content": (
                    "Temos iPad 11 128 GB por R$ 3.100,00. "
                    "Não temos iPad Air; nem iPad 10 seminovo."
                ),
            }
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPad 11 128 GB" in decision.reply
    assert "Preço à vista: R$ 3.100,00" in decision.reply
    assert "R$ 2.700,00" not in decision.reply


@pytest.mark.asyncio
async def test_installment_count_followup_keeps_capacity_from_previous_simulation(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-16-pro-max-256-natural",
            name="IPHONE 16 PRO MAX",
            category="Celular",
            capacity="256GB",
            color="TITANIO NATURAL",
            condition="NOVO LACRADO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=5170.0,
            source="google_sheets",
            search_text=(
                "iphone 16 pro max 256 gb titanio natural celular novo lacrado"
            ),
        ),
        InventoryItem(
            external_id="iphone-16-pro-max-512-natural",
            name="IPHONE 16 PRO MAX",
            category="Celular",
            capacity="512GB",
            color="TITANIO NATURAL",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=5510.0,
            battery_health=91,
            search_text=(
                "iphone 16 pro max 512 gb titanio natural celular seminovo bateria 91"
            ),
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "10 vezes",
        history=[
            {
                "role": "user",
                "content": "Tem o iPhone 16 Pro Max seminovo de 512GB?",
            },
            {
                "role": "assistant",
                "content": (
                    "Sim 😊 Encontrei estas opções de IPHONE 16 PRO MAX disponíveis:\n"
                    "• IPHONE 16 PRO MAX — TITÂNIO NATURAL — 512GB — SEMINOVO — "
                    "R$ 5.510,00 | Bat: 91%"
                ),
            },
            {
                "role": "user",
                "content": "Vocês parcelam em quantas vezes?",
            },
            {
                "role": "assistant",
                "content": (
                    "Parcelamento do IPHONE 16 PRO MAX 512GB\n"
                    "Preço à vista: R$ 5.510,00\n"
                    "10x de R$ 629,00 (total R$ 6.289,95)\n"
                    "Valores calculados para pagamento no cartão de crédito."
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert "Parcelamento do IPHONE 16 PRO MAX 512GB" in decision.reply
    assert "Preço à vista: R$ 5.510,00" in decision.reply
    assert "10x de R$ 629,00" in decision.reply
    assert "256GB" not in decision.reply
    assert "R$ 5.170,00" not in decision.reply


@pytest.mark.asyncio
async def test_installment_question_after_delivery_keeps_unique_battery_matched_iphone(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-16-pro-max-256-desert-89",
            name="IPHONE 16 PRO MAX",
            category="Celular",
            capacity="256GB",
            color="TITÂNIO DESERTO",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=5170,
            battery_health=89,
            search_text="iphone 16 pro max 256 gb titanio deserto seminovo bateria 89",
        ),
        InventoryItem(
            external_id="iphone-16-pro-max-256-black-85",
            name="IPHONE 16 PRO MAX",
            category="Celular",
            capacity="256GB",
            color="TITÂNIO PRETO",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=5280,
            battery_health=85,
            search_text="iphone 16 pro max 256 gb titanio preto seminovo bateria 85",
        ),
        InventoryItem(
            external_id="iphone-16-pro-max-512-natural-91",
            name="IPHONE 16 PRO MAX",
            category="Celular",
            capacity="512GB",
            color="TITÂNIO NATURAL",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=5510,
            battery_health=91,
            search_text="iphone 16 pro max 512 gb titanio natural seminovo bateria 91",
        ),
        InventoryItem(
            external_id="iphone-17-pro-max-256",
            name="IPHONE 17 PRO MAX",
            category="Celular",
            capacity="256GB",
            color="PRATEADO",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=6600,
            battery_health=100,
            search_text="iphone 17 pro max 256 gb prateado seminovo bateria 100",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_path), settings, offline=True)

    decision = await agent.respond(
        "Vocês parcelam em quantas vezes?",
        history=[
            {
                "role": "user",
                "content": "Olá queria saber os valores do iPhone 16 Pro Max e do 17 Pro Max",
            },
            {
                "role": "assistant",
                "content": (
                    "Encontrei o iPhone 16 Pro Max 256GB seminovo por R$ 5.170,00, bateria 89%; "
                    "iPhone 16 Pro Max 256GB seminovo por R$ 5.280,00, bateria 85%; "
                    "iPhone 16 Pro Max 512GB seminovo por R$ 5.510,00, bateria 91%; "
                    "e iPhone 17 Pro Max 256GB seminovo por R$ 6.600,00, bateria 100%."
                ),
            },
            {"role": "user", "content": "iPhone 16 Pro Max 91 de bateria"},
            {"role": "user", "content": "Vocês entregam?"},
            {
                "role": "assistant",
                "content": (
                    "Enviamos para Curitiba e região por motoboy. Para fora de Curitiba, "
                    "enviamos por Sedex."
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert "Parcelamento do IPHONE 16 PRO MAX 512GB" in decision.reply
    assert "Preço à vista: R$ 5.510,00" in decision.reply
    assert "256GB" not in decision.reply
    assert "IPHONE 17 PRO MAX" not in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("request_text", "expected_price", "other_condition_price"),
    [
        ("quanto fica o parcelamento do seminovo?", "7.040,00", "8.000,00"),
        (
            "quanto fica o parcelamento do iPhone 17 Pro Max 256GB seminovo "
            "com carregador novo?",
            "7.040,00",
            "8.000,00",
        ),
        ("quanto fica o parcelamento do lacrado?", "8.000,00", "7.040,00"),
    ],
)
async def test_installment_followup_uses_current_condition_not_previous_table(
    tmp_path,
    request_text,
    expected_price,
    other_condition_price,
):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-17-pro-max-256-used",
            name="IPHONE 17 PRO MAX",
            category="Celular",
            capacity="256GB",
            color="PRATEADO",
            condition=None,
            availability="Disponivel para venda",
            quantity=1,
            price_brl=7040.0,
            battery_health=100,
            search_text="iphone 17 pro max prateado 256gb celular seminovo",
        ),
        InventoryItem(
            external_id="iphone-17-pro-max-512-used",
            name="IPHONE 17 PRO MAX",
            category="Celular",
            capacity="512GB",
            color="AZUL INTENSO",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=7400.0,
            battery_health=100,
            search_text="iphone 17 pro max azul intenso 512gb celular seminovo",
        ),
    ]
    cache.sealed_cache.items.append(
        InventoryItem(
            external_id="sheet:iphone-17-pro-max-256-sealed",
            name="IPHONE 17 PRO MAX",
            capacity="256GB",
            price_brl=8000.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 17 pro max 256gb novo lacrado",
        )
    )
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_path), settings, offline=True)

    decision = await agent.respond(
        request_text,
        history=[
            {
                "role": "user",
                "content": "Gostaria de saber se vocês têm iPhone 17 Pro Max novo lacrado ou seminovo",
            },
            {
                "role": "assistant",
                "content": (
                    "Seminovos disponíveis:\n"
                    "• IPHONE 17 PRO MAX — PRATEADO — 256GB — SEMINOVO — R$ 7.040,00\n"
                    "• IPHONE 17 PRO MAX — AZUL INTENSO — 512GB — SEMINOVO — R$ 7.400,00\n"
                    "Novo lacrado por encomenda: iPhone 17 Pro Max 256GB — R$ 8.000,00"
                ),
            },
            {"role": "user", "content": "Como funciona o parcelamento?"},
            {
                "role": "assistant",
                "content": (
                    "Parcelamento do iPhone 17 Pro Max 256 GB\n"
                    "Preço à vista: R$ 8.000,00\n1x de R$ 8.416,62"
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do IPHONE 17 PRO MAX 256GB" in decision.reply
    assert f"Preço à vista: R$ {expected_price}" in decision.reply
    assert f"R$ {other_condition_price}" not in decision.reply



@pytest.mark.asyncio
async def test_installment_followup_resolves_silver_color_alias(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-17-pro-max-silver",
            name="IPHONE 17 PRO MAX",
            category="Celular",
            capacity="256 GB",
            color="PRATA",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=7040,
            search_text="iphone 17 pro max prata 256 gb celular seminovo",
        )
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_path), settings, offline=True)
    decision = await agent.respond(
        "Como fica o parcelamento do seminovo prata?",
        history=[{
            "role": "assistant",
            "content": "iPhone 17 Pro Max 256 GB seminovo prata por R$ 7.040,00.",
        }],
    )
    assert "Preço à vista: R$ 7.040,00" in decision.reply
    assert "12x de R$" in decision.reply

@pytest.mark.parametrize(
    "message",
    ["Quanto fica em 10x?", "Consegue simular em até 10x?"],
)
@pytest.mark.asyncio
async def test_installment_followup_after_ready_stock_question_uses_offered_macbook_neo(
    tmp_path, message,
):
    cache, settings = build_cache(tmp_path)
    cache.items = []
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:macbook-neo-256",
            name="MacBook Neo 2026 13",
            category="MacBook",
            capacity="256 GB",
            color="Prateado",
            condition="NOVO LACRADO",
            availability="Por encomenda",
            quantity=0,
            price_brl=4800.0,
            source="google_sheets",
            search_text=(
                "macbook neo 2026 13 prateado 256 gb novo lacrado por encomenda"
            ),
        )
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        message,
        history=[
            {"role": "user", "content": "Oi, vc tem Mac neo?"},
            {
                "role": "assistant",
                "content": (
                    "Sim 😊 Encontrei estas opções de MacBook Neo 2026 13\" disponíveis:\n"
                    "📦 Novos lacrados por encomenda:\n"
                    "• MacBook Neo 2026 13\" — Prateado | Azul | Amarelo | Rosa — "
                    "8 / 256 GB — NOVO LACRADO — R$ 4.800,00. Os lacrados são por "
                    "encomenda, com prazo de 1 semana."
                ),
            },
            {
                "role": "user",
                "content": "Pra pegar em Ctba vc tem a pronta entrega já?",
            },
            {
                "role": "assistant",
                "content": (
                    "Não localizei esse modelo a pronta entrega no estoque no momento. "
                    "Se quiser, posso consultar opções por encomenda ou outros modelos."
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert "Parcelamento do MacBook Neo 2026 13 256 GB" in decision.reply
    assert "Preço à vista: R$ 4.800,00" in decision.reply
    assert "10x de R$" in decision.reply
    assert "1x de R$" in decision.reply
    assert "18x de R$" in decision.reply


@pytest.mark.parametrize(
    ("newer_offer", "expected_model"),
    [
        ("AirPods Pro 3 256 GB — R$ 2.100,00", "AirPods Pro 3"),
        ("Apple Watch SE 3 GPS 40 mm — R$ 1.700,00", "Apple Watch SE 3"),
    ],
)
def test_installment_context_prefers_newer_supported_family_over_old_macbook(
    newer_offer,
    expected_model,
):
    history = [
        {"role": "assistant", "content": "MacBook Neo 2026 13 256 GB — R$ 4.800,00"},
        {"role": "user", "content": f"Pode ver {expected_model}?"},
        {"role": "assistant", "content": newer_offer},
    ]

    query = _installment_context_query("Quanto fica em 10x?", history)

    assert expected_model in query
    assert "MacBook Neo" not in query


@pytest.mark.asyncio
async def test_chat_followup_quantas_vezes_simulates_requested_sealed_iphone_15(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-15-rosa-seminovo",
            name="iPhone 15",
            category="Celular",
            capacity="128 GB",
            color="ROSA",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=2820.0,
            search_text="iphone 15 rosa 128 gb celular seminovo",
        )
    ]
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:iphone-15-lacrado",
            name="iPhone 15",
            capacity="128 GB",
            price_brl=4400.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 15 rosa amarelo verde azul preto 128 gb novo lacrado",
        )
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "sim eu gostaria do lacrado\nquantas vezes ?",
        history=[
            {"role": "user", "content": "olá"},
            {
                "role": "assistant",
                "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
            },
            {
                "role": "user",
                "content": (
                    "gostaria de saber se os iphones são novos ou semi ? e em quantas vezes "
                    "pode fazer o 15"
                ),
            },
            {
                "role": "assistant",
                "content": (
                    "Bom dia! Temos o iPhone 15 novo lacrado, 128 GB, por R$ 4.400. "
                    "Trabalhamos por encomenda, com entrega em até 1 semana e pagamento "
                    "antecipado para envio. Para seminovo, não encontrei opção disponível "
                    "no momento. Quer que eu simule o parcelamento no cartão?"
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPhone 15 128 GB" in decision.reply
    assert "Preço à vista: R$ 4.400,00" in decision.reply
    assert "1x de" in decision.reply
    assert "18x de" in decision.reply
    assert "R$ 2.820,00" not in decision.reply


@pytest.mark.asyncio
async def test_explicit_iphone_15_color_quantas_vezes_keeps_prior_sealed_request(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-15-rosa-seminovo",
            name="iPhone 15",
            category="Celular",
            capacity="128 GB",
            color="ROSA",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=2820.0,
            search_text="iphone 15 rosa 128 gb celular seminovo",
        )
    ]
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:iphone-15-lacrado",
            name="iPhone 15",
            capacity="128 GB",
            price_brl=4400.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 15 rosa amarelo verde azul preto 128 gb novo lacrado",
        )
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "iphone 15 rosa em quantas vezes ?",
        history=[
            {
                "role": "user",
                "content": (
                    "gostaria de saber se os iphones são novos ou semi ? e em quantas vezes "
                    "pode fazer o 15"
                ),
            },
            {
                "role": "assistant",
                "content": (
                    "Bom dia! Temos o iPhone 15 novo lacrado, 128 GB, por R$ 4.400. "
                    "Trabalhamos por encomenda, com entrega em até 1 semana e pagamento "
                    "antecipado para envio. Para seminovo, não encontrei opção disponível "
                    "no momento. Quer que eu simule o parcelamento no cartão?"
                ),
            },
            {
                "role": "user",
                "content": "sim eu gostaria do lacrado\nquantas vezes ?",
            },
            {
                "role": "assistant",
                "content": (
                    "Sim 😊 Encontrei estas opções de iPhone 15 disponíveis:\n"
                    "• iPhone 15 — Rosa | Amarelo | Verde | Azul | Preto — 128 GB — "
                    "NOVO LACRADO — R$ 4.400,00 | Bat: não se aplica"
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPhone 15 128 GB" in decision.reply
    assert "Preço à vista: R$ 4.400,00" in decision.reply
    assert "1x de" in decision.reply
    assert "18x de" in decision.reply
    assert "R$ 2.820,00" not in decision.reply


def test_installment_context_prefers_explicit_current_model_over_stale_catalog_answer():
    history = [
        {
            "role": "assistant",
            "content": (
                "Seminovos disponíveis:\n"
                "- iPhone XR 64 GB - BRANCO - SEMINOVO — R$ 500,00"
            ),
        },
        {
            "role": "assistant",
            "content": (
                "Taxas do cartão na máquina física:\n"
                "1x: 4,95%\n"
                "2x: 5,62%\n"
                "Qual modelo e capacidade você gostaria de simular?"
            ),
        },
    ]

    query = _installment_context_query("Do iPhone 12", history)

    assert query == "Do iPhone 12"


@pytest.mark.asyncio
async def test_rate_followup_simulates_the_current_model_after_an_xr_catalog_answer(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-xr-64",
            name="iPhone XR",
            category="Celular Apple",
            capacity="64 GB",
            condition="SEMINOVO",
            availability="Disponível",
            quantity=1,
            price_brl=500.0,
            search_text="iphone xr 64 gb branco seminovo celular apple",
        ),
        InventoryItem(
            external_id="iphone-12-128",
            name="iPhone 12",
            category="Celular Apple",
            capacity="128 GB",
            condition="SEMINOVO",
            availability="Disponível",
            quantity=1,
            price_brl=2200.0,
            search_text="iphone 12 128 gb seminovo celular apple",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Do iPhone 12",
        history=[
            {
                "role": "assistant",
                "content": (
                    "Seminovos disponíveis:\n"
                    "- iPhone XR 64 GB - BRANCO - SEMINOVO — R$ 500,00"
                ),
            },
            {
                "role": "assistant",
                "content": (
                    "Taxas do cartão na máquina física:\n"
                    "1x: 4,95%\n"
                    "2x: 5,62%\n"
                    "Qual modelo e capacidade você gostaria de simular?"
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPhone 12 128 GB" in decision.reply
    assert "Preço à vista: R$ 2.200,00" in decision.reply
    assert "Parcelamento do iPhone XR" not in decision.reply


@pytest.mark.asyncio
async def test_specific_installment_request_returns_full_comparison_table(tmp_path):
    settings = Settings(mercado_cache_ttl_seconds=60, faq_path="data/faq.yaml")
    cache = StoreCatalogCache(
        FakeMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-13-pro-max-256-green",
            name="iPhone 13 Pro Max",
            capacity="256 GB",
            color="Verde Alpino",
            category="Celular",
            condition="seminovo",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=3160.0,
            battery_health=90,
            search_text=(
                "iphone 13 pro max 256 gb verde alpino celular seminovo "
                "bateria 90"
            ),
        )
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Quanto fica em 5 ou 6 X",
        history=[
            {
                "role": "assistant",
                "content": (
                    "O iPhone 13 Pro Max 512 GB Grafite do anúncio não está disponível. "
                    "Temos esta opção: iPhone 13 Pro Max 256 GB Verde Alpino — "
                    "seminovo, bateria 90%, R$ 3.160."
                ),
            },
            {"role": "user", "content": "só tem verde?"},
            {"role": "user", "content": "Tem outras opções?"},
            {
                "role": "assistant",
                "content": (
                    "No momento, para o iPhone 13 Pro Max, temos apenas esta opção "
                    "disponível: iPhone 13 Pro Max 256 GB Verde Alpino — seminovo, "
                    "bateria 90%, R$ 3.160."
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "1x de" in decision.reply
    assert "5x de" in decision.reply
    assert "6x de" in decision.reply
    assert "18x de" in decision.reply


@pytest.mark.asyncio
async def test_specific_installment_keeps_selected_battery_on_short_followup(tmp_path):
    settings = Settings(mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        FakeMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    low_battery = InventoryItem(
        external_id="14-pro-max-128-81",
        name="IPHONE 14 PRO MAX",
        category="Celular",
        capacity="128GB",
        color="ROXO",
        condition="SEMINOVO",
        availability="Disponivel para venda",
        quantity=1,
        price_brl=3140.0,
        battery_health=81,
        search_text="iphone 14 pro max roxo 128 gb bateria 81 celular seminovo",
    )
    selected = low_battery.model_copy(
        update={
            "external_id": "14-pro-max-128-86",
            "price_brl": 3300.0,
            "battery_health": 86,
            "search_text": "iphone 14 pro max roxo 128 gb bateria 86 celular seminovo",
        }
    )
    cache.items = [low_battery, selected]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Bateria 86%",
        history=[
            {"role": "user", "content": "Parcelado ficaria quantos em 12x?"},
            {
                "role": "assistant",
                "content": "Claro! Para qual aparelho voce quer simular em 12x?",
            },
            {"role": "user", "content": "14 pro Max Roxo 128 gb bateria 86%"},
            {
                "role": "assistant",
                "content": (
                    "Encontrei duas opcoes de iPhone 14 Pro Max roxo, 128 GB: "
                    "R$ 3.140 (bateria 81%) e R$ 3.300 (bateria 86%)."
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "R$ 3.300,00" in decision.reply
    assert "12x de R$ 319,95" in decision.reply
    assert "R$ 3.140,00" not in decision.reply


@pytest.mark.asyncio
async def test_batched_model_and_installment_question_keeps_selected_iphone(tmp_path):
    settings = Settings(mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        FakeMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="14-plus-blue-128",
            name="IPHONE 14 PLUS",
            category="Celular",
            capacity="128GB",
            color="AZUL",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=2250.0,
            battery_health=97,
            search_text="iphone 14 plus azul 128 gb celular seminovo",
        ),
        InventoryItem(
            external_id="14-plus-star-128",
            name="IPHONE 14 PLUS",
            category="Celular",
            capacity="128GB",
            color="ESTELAR",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=2250.0,
            battery_health=97,
            search_text="iphone 14 plus estelar 128 gb celular seminovo",
        ),
        InventoryItem(
            external_id="14-pro-purple-128",
            name="IPHONE 14 PRO",
            category="Celular",
            capacity="128GB",
            color="ROXO PROFUNDO",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=2930.0,
            battery_health=85,
            search_text="iphone 14 pro roxo profundo 128 gb celular seminovo",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "14 plus azul\nEm 8 vezes ficaria quantos?",
        history=[
            {"role": "user", "content": "14 plus 14 pro"},
            {
                "role": "assistant",
                "content": (
                    "Temos iPhone 14 Plus azul e estelar, além de iPhone 14 Pro roxo. "
                    "Qual deles prefere simular no cartão?"
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do IPHONE 14 PLUS 128GB" in decision.reply
    assert "8x de R$ 315,37" in decision.reply
    assert "não localizei" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_current_bare_capacity_wins_over_historical_multi_unit_context(tmp_path):
    settings = Settings(mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        FakeMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="15-pro-512",
            name="IPHONE 15 PRO",
            category="Celular",
            capacity="512GB",
            color="TITÂNIO PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3900.0,
            battery_health=89,
            search_text="iphone 15 pro titanio preto 512 gb celular seminovo",
        ),
        InventoryItem(
            external_id="15-pro-128-black",
            name="IPHONE 15 PRO",
            category="Celular",
            capacity="128GB",
            color="TITÂNIO PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3530.0,
            battery_health=88,
            search_text="iphone 15 pro titanio preto 128 gb celular seminovo",
        ),
        InventoryItem(
            external_id="15-pro-128-natural",
            name="IPHONE 15 PRO",
            category="Celular",
            capacity="128GB",
            color="TITÂNIO NATURAL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3410.0,
            battery_health=86,
            search_text="iphone 15 pro titanio natural 128 gb celular seminovo",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "quanto fica o pro de 512 em 12x",
        history=[
            {"role": "user", "content": "boa noite, tudo bem?"},
            {
                "role": "assistant",
                "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
            },
            {"role": "user", "content": "ainda tem o 15 pro disponível?"},
            {
                "role": "assistant",
                "content": (
                    "Sim 😊 Encontrei estas opções de IPHONE 15 PRO disponíveis:\n"
                    "• IPHONE 15 PRO — TITÂNIO PRETO — 512GB — SEMINOVO — "
                    "R$ 3.900,00 | Bat: 89%\n"
                    "• IPHONE 15 PRO — TITÂNIO PRETO — 128GB — SEMINOVO — "
                    "R$ 3.530,00 | Bat: 88%\n"
                    "• IPHONE 15 PRO — TITÂNIO NATURAL — 128GB — SEMINOVO — "
                    "R$ 3.410,00 | Bat: 86%"
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do IPHONE 15 PRO 512GB" in decision.reply
    assert "Preço à vista: R$ 3.900,00" in decision.reply
    assert "12x de R$ 378,13 (total R$ 4.537,52)" in decision.reply
    assert "128GB" not in decision.reply


@pytest.mark.asyncio
async def test_model_answer_after_photo_simulation_prompt_routes_to_installment_choice(tmp_path):
    settings = Settings(mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        FakeMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="15-pro-128-black",
            name="IPHONE 15 PRO",
            category="Celular",
            capacity="128GB",
            color="TITÂNIO PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3530.0,
            battery_health=88,
            photo_urls=["https://photos.example/15-pro-128-black.jpg"],
            search_text="iphone 15 pro titanio preto 128 gb celular seminovo",
        ),
        InventoryItem(
            external_id="15-pro-128-natural",
            name="IPHONE 15 PRO",
            category="Celular",
            capacity="128GB",
            color="TITÂNIO NATURAL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3410.0,
            battery_health=86,
            photo_urls=["https://photos.example/15-pro-128-natural.jpg"],
            search_text="iphone 15 pro titanio natural 128 gb celular seminovo",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "iPhone 15 pro 128GB titânio",
        history=[
            {"role": "user", "content": "Quais opções vcs tem até 3.900 ?"},
            {
                "role": "assistant",
                "content": (
                    "Até R$ 3.900, temos:\n"
                    "• iPhone 15 Pro 128GB Titânio natural — R$ 3.410 | bateria 86%\n"
                    "• iPhone 15 Pro 128GB Titânio preto — R$ 3.530 | bateria 88%"
                ),
            },
            {"role": "user", "content": "Teria fotos de 15 pro 128gb"},
            {
                "role": "assistant",
                "content": "Claro! Seguem as fotos do IPHONE 15 PRO 128GB.",
            },
            {"role": "user", "content": "Simula esse em 8 vezes"},
            {
                "role": "assistant",
                "content": (
                    "Claro! Qual é o modelo e a capacidade do aparelho para eu fazer "
                    "a simulação completa de 1x a 18x?"
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "não localizei" not in decision.reply.lower()
    assert "qual delas você quer simular" in decision.reply.lower()
    assert "R$ 3.530,00" in decision.reply
    assert "R$ 3.410,00" in decision.reply
    assert set(decision.product_references) == {
        "15-pro-128-black",
        "15-pro-128-natural",
    }


@pytest.mark.asyncio
async def test_missing_seminew_installment_offers_available_seminew_models(tmp_path):
    cache, settings = build_cache(tmp_path)
    settings.openai_api_key = None
    cache.items = [
        InventoryItem(
            external_id="12-128",
            name="iPhone 12",
            capacity="128 GB",
            category="Celular",
            condition="seminovo",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=1600.0,
            battery_health=88,
            search_text="iphone 12 128 gb celular seminovo",
        ),
        InventoryItem(
            external_id="14-256",
            name="iPhone 14",
            capacity="256 GB",
            category="Celular",
            condition="seminovo",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=2200.0,
            battery_health=91,
            search_text="iphone 14 256 gb celular seminovo",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=False)

    decision = await agent.respond(
        "consegue simular com 128GB e com o de 256, por gentileza? isso ate 10x por gentileza",
        history=[
            {
                "role": "assistant",
                "content": "Claro! O iPhone 13 pode ser de 128 GB ou 256 GB. Qual capacidade voce prefere?",
            }
        ],
    )

    assert decision.handoff is False
    assert "outro modelo" in decision.reply.lower()
    assert "seminovos dispon" in decision.reply.lower()
    assert "iPhone 12" in decision.reply
    assert "iPhone 14" in decision.reply
    assert "Novos lacrados" not in decision.reply


@pytest.mark.asyncio
async def test_installment_prompt_simulates_each_requested_model_with_its_own_details(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="16-pro-128-battery-100",
            name="iPhone 16 Pro",
            capacity="128 GB",
            category="Celular",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=4320.0,
            battery_health=100,
            source="mercado_phone",
            search_text="iphone 16 pro 128 gb celular seminovo bateria 100",
        ),
        InventoryItem(
            external_id="16-pro-128-battery-90",
            name="iPhone 16 Pro",
            capacity="128 GB",
            category="Celular",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=3990.0,
            battery_health=90,
            source="mercado_phone",
            search_text="iphone 16 pro 128 gb celular seminovo bateria 90",
        ),
        InventoryItem(
            external_id="17-pro-max-256-used",
            name="iPhone 17 Pro Max",
            capacity="256 GB",
            category="Celular",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=7600.0,
            battery_health=100,
            source="mercado_phone",
            search_text="iphone 17 pro max 256 gb celular seminovo bateria 100",
        ),
    ]
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:16-pro-128-sealed",
            name="iPhone 16 Pro",
            capacity="128 GB",
            price_brl=4900.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 16 pro 128 gb novo lacrado",
        ),
        InventoryItem(
            external_id="sheet:17-pro-max-256-sealed",
            name="iPhone 17 Pro Max",
            capacity="256 GB",
            price_brl=8100.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 17 pro max 256 gb novo lacrado",
        ),
        InventoryItem(
            external_id="sheet:17-pro-max-512-sealed",
            name="iPhone 17 Pro Max",
            capacity="512 GB",
            price_brl=8800.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 17 pro max 512 gb novo lacrado",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "O 16 pro semi-novo 100% e o 17 pro Max lacrado de 256",
        history=[
            {
                "role": "user",
                "content": "Vocês parcelam em quantas vezes no cartão de crédito?",
            },
            {
                "role": "assistant",
                "content": (
                    "Parcelamos em até 18x no cartão de crédito, na máquina física, "
                    "com juros que variam conforme o valor e a quantidade de parcelas. "
                    "Qual modelo e capacidade você gostaria de simular?"
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPhone 16 Pro 128 GB" in decision.reply
    assert "Preço à vista: R$ 4.320,00" in decision.reply
    assert "Parcelamento do iPhone 17 Pro Max 256 GB" in decision.reply
    assert "Preço à vista: R$ 8.100,00" in decision.reply
    assert "R$ 3.990,00" not in decision.reply
    assert "R$ 7.600,00" not in decision.reply
    assert "R$ 8.800,00" not in decision.reply
    assert decision.reply.count("18x de") == 2


@pytest.mark.asyncio
async def test_literal_iphone_16_128_installment_after_catalog_sends_both_conditions(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-16-128-black-used",
            name="IPHONE 16",
            category="Celular",
            capacity="128 GB",
            color="PRETO",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=3750.0,
            battery_health=90,
            source="mercado_phone",
            search_text="iphone 16 preto 128 gb seminovo bateria 90",
        ),
        InventoryItem(
            external_id="iphone-16-256-black-used",
            name="IPHONE 16",
            category="Celular",
            capacity="256 GB",
            color="PRETO",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=3850.0,
            battery_health=88,
            source="mercado_phone",
            search_text="iphone 16 preto 256 gb seminovo bateria 88",
        ),
    ]
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:iphone-16-128-sealed",
            name="iPhone 16",
            capacity="128 GB",
            price_brl=4900.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text=(
                "iphone 16 azul ultramarino verde acinzentado rosa branco preto "
                "128 gb novo lacrado"
            ),
        )
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    conversation = [
        {"role": "user", "content": "Olá bom dia."},
        {"role": "assistant", "content": "Olá, bom dia! 😊 Como posso te ajudar?"},
        {
            "role": "user",
            "content": "Gostaria de saber se vcs tem o iPhone 16 á venda",
        },
        {
            "role": "assistant",
            "content": (
                "Sim 😊 Encontrei estas opções de IPHONE 16 disponíveis:\n"
                "📱 Seminovos disponíveis para pronta entrega:\n"
                "• IPHONE 16 — PRETO — 128GB — SEMINOVO — R$ 3.750,00 | Bat: 90%\n"
                "• IPHONE 16 — PRETO — 256GB — SEMINOVO — R$ 3.850,00 | Bat: 88%\n"
                "📦 Novos lacrados por encomenda:\n"
                "• iPhone 16 — Azul Ultramarino | Verde-acinzentado |  Rosa | Branco | "
                "Preto — 128 GB — NOVO LACRADO — R$ 4.900,00 | Bat: não se aplica\n"
                "Os lacrados são por encomenda, com prazo de 1 semana. Em qualquer envio, "
                "inclusive por motoboy ou Sedex, o pagamento deve ser antecipado antes do "
                "despacho; na retirada na loja, o pagamento é feito na hora."
            ),
        },
        {"role": "user", "content": "Vcs parcelam em até quantas vezes?"},
        {
            "role": "assistant",
            "content": (
                "Parcelamento do IPHONE 16 256GB\n"
                "Preço à vista: R$ 3.850,00\n"
                "1x de R$ 4.050,50 (total R$ 4.050,50)\n"
                "2x de R$ 2.039,63 (total R$ 4.079,25)\n"
                "3x de R$ 1.376,38 (total R$ 4.129,13)\n"
                "4x de R$ 1.041,22 (total R$ 4.164,86)\n"
                "5x de R$ 839,88 (total R$ 4.199,39)\n"
                "6x de R$ 707,07 (total R$ 4.242,42)\n"
                "7x de R$ 610,70 (total R$ 4.274,93)\n"
                "8x de R$ 539,64 (total R$ 4.317,11)\n"
                "9x de R$ 484,62 (total R$ 4.361,62)\n"
                "10x de R$ 439,50 (total R$ 4.394,98)\n"
                "11x de R$ 402,11 (total R$ 4.423,25)\n"
                "12x de R$ 373,28 (total R$ 4.479,35)\n"
                "13x de R$ 348,42 (total R$ 4.529,41)\n"
                "14x de R$ 326,60 (total R$ 4.572,45)\n"
                "15x de R$ 307,02 (total R$ 4.605,26)\n"
                "16x de R$ 290,26 (total R$ 4.644,15)\n"
                "17x de R$ 276,18 (total R$ 4.695,12)\n"
                "18x de R$ 264,71 (total R$ 4.764,85)\n"
                "Valores calculados para pagamento no cartão de crédito."
            ),
        },
        {"role": "user", "content": "eu queria o iPhone 16 de 128 gb"},
        {
            "role": "assistant",
            "content": (
                "Sim 😊 Encontrei estas opções de IPHONE 16 disponíveis:\n"
                "📱 Seminovos disponíveis para pronta entrega:\n"
                "• IPHONE 16 — PRETO — 128GB — SEMINOVO — R$ 3.750,00 | Bat: 90%\n"
                "📦 Novos lacrados por encomenda:\n"
                "• iPhone 16 — Azul Ultramarino | Verde-acinzentado |  Rosa | Branco | "
                "Preto — 128 GB — NOVO LACRADO — R$ 4.900,00 | Bat: não se aplica\n"
                "Os lacrados são por encomenda, com prazo de 1 semana. Em qualquer envio, "
                "inclusive por motoboy ou Sedex, o pagamento deve ser antecipado antes do "
                "despacho; na retirada na loja, o pagamento é feito na hora."
            ),
        },
    ]

    decision = await agent.respond(
        "Como funciona o parcelamento do iPhone 16 de 128 GB ?",
        history=conversation,
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert "Opção seminova" in decision.reply
    assert "Parcelamento do IPHONE 16 128 GB" in decision.reply
    assert "Preço à vista: R$ 3.750,00" in decision.reply
    assert "Opção novo lacrado por encomenda" in decision.reply
    assert "Parcelamento do iPhone 16 128 GB" in decision.reply
    assert "Preço à vista: R$ 4.900,00" in decision.reply
    assert decision.reply.count("\n1x de") == 2
    assert decision.reply.count("18x de") == 2
    assert "R$ 3.850,00" not in decision.reply
    assert "256 GB" not in decision.reply
    assert "Vou encaminhar" not in decision.reply


@pytest.mark.asyncio
async def test_installment_followup_uses_offered_sealed_price_after_no_interest_question(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-16-128-black-used",
            name="IPHONE 16",
            category="Celular",
            capacity="128 GB",
            color="PRETO",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=3750.0,
            battery_health=90,
            source="mercado_phone",
            search_text="iphone 16 preto 128 gb seminovo bateria 90",
        ),
    ]
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:iphone-16-128-white-sealed",
            name="iPhone 16",
            category="Novo lacrado",
            capacity="128 GB",
            price_brl=4700.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 16 branco 128 gb novo lacrado",
        )
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "Vocês têm o iPhone 16?"},
        {
            "role": "assistant",
            "content": (
                "O iPhone 16 128 GB branco novo lacrado custa R$ 4.700. "
                "Trabalhamos por encomenda, com prazo de 1 semana. No seminovo, "
                "não encontrei a cor branca; temos opções em preto e ultramarino. "
                "Quer seguir com o lacrado ou ver as opções seminovas?"
            ),
        },
        {"role": "user", "content": "4700 sem juros?"},
        {
            "role": "assistant",
            "content": (
                "Não há parcelamento sem juros no cartão de crédito na máquina física: "
                "há a taxa de juros da máquina. O acréscimo varia conforme o valor "
                "passado no cartão e a quantidade de parcelas."
            ),
        },
    ]

    decision = await agent.respond(
        "simula pra mim em 7, 8 e 9x por favor",
        history=history,
    )

    assert decision.handoff is False
    assert "Não localizei esse produto seminovo" not in decision.reply
    assert "Parcelamento do iPhone 16 128 GB" in decision.reply
    assert "Preço à vista: R$ 4.700,00" in decision.reply
    assert "7x de" in decision.reply
    assert "8x de" in decision.reply
    assert "9x de" in decision.reply


@pytest.mark.asyncio
async def test_multi_count_installment_request_keeps_explicit_model_alias(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-15-128-used",
            name="iPhone 15",
            category="Celular",
            capacity="128 GB",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=3200.0,
            source="mercado_phone",
            search_text="iphone 15 128 gb celular seminovo",
        ),
        InventoryItem(
            external_id="iphone-16-pro-256-used",
            name="iPhone 16 Pro",
            category="Celular",
            capacity="256 GB",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=5170.0,
            source="mercado_phone",
            search_text="iphone 16 pro 256 gb celular seminovo",
        ),
    ]
    cache.sealed_cache.items = []
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "simula o 16 Pro em 7, 8 e 9x",
        history=[
            {
                "role": "assistant",
                "content": "Parcelamento do iPhone 15 128 GB — preço à vista R$ 3.200,00.",
            }
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPhone 16 Pro 256 GB" in decision.reply
    assert "Preço à vista: R$ 5.170,00" in decision.reply
    assert "iPhone 15" not in decision.reply


@pytest.mark.asyncio
async def test_installment_counts_with_repeated_em_keep_selected_iphone15_from_catalog_reply(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="11662881",
            name="IPHONE 15 PRO",
            category="Celular Apple",
            capacity="256GB",
            color="TITÂNIO PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3410.0,
            battery_health=81,
            search_text=(
                "iphone 15 pro titanio preto 256gb seminovo bateria 81 celular apple"
            ),
        )
    ]
    cache.sealed_cache.items = []
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
        {
            "role": "assistant",
            "content": (
                "Agradecemos sua mensagem. Não estamos disponíveis no momento, "
                "mas entraremos em contato assim que possível."
            ),
        },
        {
            "role": "user",
            "content": (
                "Olá, entro em contato para saber mais informações sobre o produto "
                "IPHONE 15 PRO 256gb TITÂNIO PRETO de código (estoque): 11662881 "
                "visto no catálogo online "
                "https://app.mercadophone.tech/index.php?class=CatalogoProdutoView&tag=cwbiphones&"
                "produto_id=11662881&catalogo_produto_id=0"
            ),
        },
        {
            "role": "assistant",
            "content": (
                "Sim 😊 Encontrei estas opções de IPHONE 15 PRO disponíveis:\n"
                "• IPHONE 15 PRO — TITÂNIO PRETO — 256GB — SEMINOVO — "
                "R$ 3.410,00 | Bat: 81%"
            ),
        },
    ]

    decision = await agent.respond(
        "Poderia fazer uma simulação de parcelamento em 10 e em 12x por favor?",
        history=history,
    )

    assert decision.handoff is False
    assert "Parcelamento do IPHONE 15 PRO 256GB" in decision.reply
    assert "Preço à vista: R$ 3.410,00" in decision.reply
    assert "10x de" in decision.reply
    assert "12x de" in decision.reply
    assert "IPHONE 10 E" not in decision.reply
    assert "não localizei" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_explicit_iphone_model_before_em_installment_count_overrides_history(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-13-128",
            name="iPhone 13",
            category="Celular",
            capacity="128GB",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2500.0,
            search_text="iphone 13 128gb seminovo",
        ),
        InventoryItem(
            external_id="iphone-15-pro-256",
            name="iPhone 15 Pro",
            category="Celular",
            capacity="256GB",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3410.0,
            search_text="iphone 15 pro 256gb seminovo",
        ),
    ]
    cache.sealed_cache.items = []
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Simula o iPhone 13, em 12x",
        history=[
            {
                "role": "assistant",
                "content": "Encontrei iPhone 15 Pro 256 GB seminovo por R$ 3.410,00.",
            }
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPhone 13 128GB" in decision.reply
    assert "Preço à vista: R$ 2.500,00" in decision.reply
    assert "12x de" in decision.reply
    assert "iPhone 15 Pro" not in decision.reply
    assert "não localizei" not in decision.reply.lower()


def test_installment_price_reference_requires_one_matching_offer():
    history = [
        {
            "role": "assistant",
            "content": (
                "O iPhone 16 128 GB branco novo lacrado custa R$ 4.700. "
                "O iPhone 16 128 GB preto seminovo também custa R$ 4.700."
            ),
        },
        {"role": "user", "content": "4700 sem juros?"},
    ]

    assert _selected_installment_offer_context(history) is None


@pytest.mark.asyncio
async def test_catalog_device_condition_question_still_hands_off_after_installment_route_fix(tmp_path):
    cache, settings = build_cache(tmp_path)
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Como funciona a bateria do iPhone 16? Ela já foi trocada?",
        history=[
            {
                "role": "assistant",
                "content": (
                    "Encontrei o iPhone 16 128 GB seminovo disponível por R$ 3.750,00."
                ),
            }
        ],
    )

    assert decision.handoff is True
    assert "atendente" in decision.reply.lower()


@pytest.mark.asyncio
async def test_photo_reference_after_simulation_prompt_returns_both_requested_units(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-13-128-midnight-91",
            name="IPHONE 13",
            category="Celular",
            capacity="128 GB",
            color="MEIA NOITE",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=1710.0,
            battery_health=91,
            search_text="iphone 13 meia noite 128 gb seminovo bateria 91 celular",
        ),
        InventoryItem(
            external_id="iphone-13-128-midnight-89",
            name="IPHONE 13",
            category="Celular",
            capacity="128 GB",
            color="MEIA NOITE",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=1760.0,
            battery_health=89,
            search_text="iphone 13 meia noite 128 gb seminovo bateria 89 celular",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "O que tem de diferença nesses iPhones 13? [imagem]"},
        {
            "role": "assistant",
            "content": (
                "Pelo que aparece, os dois são iPhone 13 seminovos, de 128 GB e na cor "
                "Meia-noite. A diferença visível é a saúde da bateria: um está com 91% "
                "e o outro com 89%."
            ),
        },
        {"role": "user", "content": "Mas o com 91 está mais barato que o que tá com menos"},
        {"role": "assistant", "content": "Claro! Seguem as fotos do IPHONE 13 128GB."},
        {"role": "user", "content": "Simula pra mim os dois em 10 vezes"},
        {"role": "user", "content": "E 12 vezes"},
        {
            "role": "assistant",
            "content": (
                "Claro! Quais são os dois aparelhos (modelo e capacidade) que você quer "
                "simular? Aí te envio a tabela completa de 1x a 18x para cada um."
            ),
        },
    ]

    decision = await agent.respond(
        "Esses dois iPhones que me enviou as fotos",
        history=history,
    )

    assert decision.handoff is False
    assert decision.image_urls == []
    assert set(decision.product_references) == {
        "iphone-13-128-midnight-91",
        "iphone-13-128-midnight-89",
    }, decision.reply
    assert decision.reply.count("Parcelamento do IPHONE 13 128 GB") == 2
    assert "bateria 91%" in decision.reply.lower()
    assert "bateria 89%" in decision.reply.lower()
    assert "Preço à vista: R$ 1.710,00" in decision.reply
    assert "Preço à vista: R$ 1.760,00" in decision.reply
    assert decision.reply.count("10x de") == 2
    assert decision.reply.count("12x de") == 2
    assert "IPHONE 16 PRO MAX" not in decision.reply


@pytest.mark.asyncio
async def test_installment_followup_uses_selected_product_image_after_location_question(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.sealed_cache.items = []
    cache.items = [
        InventoryItem(
            external_id="iphone-17-pro-max-prateado-256",
            name="iPhone 17 Pro Max",
            category="Celular",
            capacity="256 GB",
            color="PRATEADO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=6820,
            battery_health=100,
            search_text="iphone 17 pro max prateado 256 gb seminovo bateria 100",
        ),
        InventoryItem(
            external_id="iphone-17-pro-max-prateado-512",
            name="iPhone 17 Pro Max",
            category="Celular",
            capacity="512 GB",
            color="PRATEADO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=7300,
            battery_health=95,
            search_text="iphone 17 pro max prateado 512 gb seminovo bateria 95",
        ),
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {
            "role": "user",
            "content": (
                "Vi um iPhone de vocês, 17 pro Max prata, queria saber se ele está disponível ainda"
            ),
        },
        {
            "role": "assistant",
            "content": (
                "📋 Lista completa de produtos disponíveis:\n"
                "IPHONE 14 PRO MAX ...\nIPHONE 16 PRO MAX ...\n"
                "IPHONE 17 PRO MAX — PRATEADO — 256GB — SEMINOVO — R$ 6.820,00"
            ),
        },
        {"role": "user", "content": "Onde fica a loja?"},
        {
            "role": "assistant",
            "content": (
                "Sim, temos loja física. Endereço: Avenida Nossa Senhora da Luz, 1341, "
                "Curitiba - PR. Qual horário fica melhor para você?"
            ),
        },
    ]

    decision = await agent.respond(
        "Quantas vezes consigo parcelar ele?",
        history=history,
        image_description=(
            "IPHONE 17 PRO MAX - PRATEADO - 256GB - SEMINOVO COM GARANTIA APPLE "
            "— R$ 6.820,00 | Bat: 100%"
        ),
    )

    assert decision.handoff is False
    assert "Parcelamento do iPhone 17 Pro Max 256 GB" in decision.reply
    assert "Preço à vista: R$ 6.820,00" in decision.reply
    assert "1x de" in decision.reply
    assert "18x de" in decision.reply
    assert "em até 18 vezes na máquina física" not in decision.reply


@pytest.mark.asyncio
async def test_bare_model_number_in_installment_question_overrides_last_catalog_model(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = []
    cache.sealed_cache.items = [
        InventoryItem(
            external_id="sheet:iphone-16-128",
            name="iPhone 16",
            category="Novo lacrado",
            capacity="128 GB",
            price_brl=4700.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 16 128 gb novo lacrado",
        ),
        InventoryItem(
            external_id="sheet:iphone-18-pro-max-256",
            name="iPhone 18 Pro Max",
            category="Novo lacrado",
            capacity="256 GB",
            price_brl=10100.0,
            condition="novo lacrado",
            source="google_sheets",
            search_text="iphone 18 pro max 256 gb novo lacrado",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {
            "role": "user",
            "content": "E os iphones lacrados sob encomenda demora em média quanto tempo pra chegar??",
        },
        {
            "role": "assistant",
            "content": (
                "Lista completa de produtos disponíveis:\n"
                "Novos lacrados por encomenda:\n"
                "iPhone 16\n"
                "• Azul Ultramarino, Verde-acinzentado, Rosa, Branco, Preto - 128 GB - "
                "NOVO LACRADO — R$ 4.700,00 | Bat: não se aplica\n"
                "iPhone 17E\n"
                "• Preto, Branco, Rosa - 256 GB - NOVO LACRADO — R$ 4.400,00\n"
                "iPhone 17\n"
                "• Lavanda, Azul-névoa, Sálvia, Branco, Preto - 256 GB - "
                "NOVO LACRADO — R$ 5.700,00\n"
                "iPhone 17 Air\n"
                "• Preto Espacial, Branco Nuvem, Dourado Claro, Azul-Céu - 256 GB - "
                "NOVO LACRADO — R$ 5.600,00\n"
                "iPhone 17 Pro\n"
                "• Laranja-cósmico, Azul-intenso, Prateado - 256 GB - "
                "NOVO LACRADO — R$ 7.000,00\n"
                "iPhone 17 Pro Max\n"
                "• Laranja-cósmico, Azul-intenso, Prateado - 256 GB - "
                "NOVO LACRADO — R$ 7.800,00\n"
                "iPhone 18 Pro Max\n"
                "• Bordô, Glacial, Preto, Prateado - 256 GB - "
                "NOVO LACRADO — R$ 10.100,00\n"
                "Os lacrados são por encomenda, com prazo de 1 semana."
            ),
        },
    ]

    decision = await agent.respond(
        "Você consegue me informar o valor do 16 parcela em 12x?",
        history=history,
    )

    assert decision.handoff is False
    assert "Parcelamento do iPhone 16 128 GB" in decision.reply
    assert "Preço à vista: R$ 4.700,00" in decision.reply
    assert "12x de" in decision.reply
    assert "iPhone 18 Pro Max" not in decision.reply
    assert "R$ 10.100,00" not in decision.reply


@pytest.mark.asyncio
async def test_installment_correction_after_photo_reply_keeps_both_iphone13_units(tmp_path):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id="iphone-13-128-midnight-91",
            name="IPHONE 13",
            category="Celular",
            capacity="128 GB",
            color="MEIA NOITE",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=1710.0,
            battery_health=91,
            search_text="iphone 13 meia noite 128 gb seminovo bateria 91 celular",
        ),
        InventoryItem(
            external_id="iphone-13-128-midnight-89",
            name="IPHONE 13",
            category="Celular",
            capacity="128 GB",
            color="MEIA NOITE",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=1760.0,
            battery_health=89,
            search_text="iphone 13 meia noite 128 gb seminovo bateria 89 celular",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "O que tem de diferença nesses iPhones 13? [imagem]"},
        {
            "role": "assistant",
            "content": (
                "Pelo que aparece, os dois são iPhone 13 seminovos, de 128 GB e na cor "
                "Meia-noite. A diferença visível é a saúde da bateria: um está com 91% "
                "e o outro com 89%."
            ),
        },
        {"role": "user", "content": "Mas o com 91 está mais barato que o que tá com menos"},
        {"role": "assistant", "content": "Claro! Seguem as fotos do IPHONE 13 128GB."},
        {"role": "user", "content": "Simula pra mim os dois em 10 vezes"},
        {"role": "user", "content": "E 12 vezes"},
        {
            "role": "assistant",
            "content": (
                "Claro! Quais são os dois aparelhos (modelo e capacidade) que você quer "
                "simular? Aí te envio a tabela completa de 1x a 18x para cada um."
            ),
        },
        {"role": "user", "content": "Esses dois iPhones que me enviou as fotos"},
        {
            "role": "assistant",
            "content": (
                "Encontrei o IPHONE 16 PRO MAX seminovo em mais de uma opção: "
                "512GB — TITÂNIO NATURAL; 256GB — TITÂNIO PRETO. "
                "Qual capacidade você quer que eu envie nas fotos?"
            ),
        },
        {"role": "user", "content": "Não quero a simulação dos iPhones 13"},
        {"role": "assistant", "content": "Claro! Seguem as fotos do IPHONE 13 128GB."},
    ]

    decision = await agent.respond(
        "Não quero fotos queria a sublimação em 10 e 12 vezes",
        history=history,
    )

    assert decision.handoff is False
    assert decision.image_urls == []
    assert set(decision.product_references) == {
        "iphone-13-128-midnight-91",
        "iphone-13-128-midnight-89",
    }, decision.reply
    assert decision.reply.count("Parcelamento do IPHONE 13 128 GB") == 2
    assert "bateria 91%" in decision.reply.lower()
    assert "bateria 89%" in decision.reply.lower()
    assert "Preço à vista: R$ 1.710,00" in decision.reply
    assert "Preço à vista: R$ 1.760,00" in decision.reply
    assert decision.reply.count("10x de") == 2
    assert decision.reply.count("12x de") == 2
    assert "IPHONE 16 PRO MAX" not in decision.reply


@pytest.mark.asyncio
async def test_installment_price_question_after_product_photos(tmp_path):
    settings = Settings(mercado_cache_ttl_seconds=60, faq_path="data/faq.yaml")
    cache = StoreCatalogCache(
        FakeMercadoClient(), settings, cache_path=tmp_path / "inventory.json"
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-13-128-estelar",
            name="iPhone 13",
            capacity="128 GB",
            color="Estelar",
            category="Celular",
            condition="seminovo",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=1800.0,
            battery_health=100,
            search_text="iphone 13 128 gb estelar celular seminovo bateria 100",
        ),
        InventoryItem(
            external_id="iphone-13-128-preto",
            name="iPhone 13",
            capacity="128 GB",
            color="Preto",
            category="Celular",
            condition="seminovo",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=1700.0,
            battery_health=90,
            search_text="iphone 13 128 gb preto celular seminovo bateria 90",
        ),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "e quanto sai o valor dele em 8 vezes",
        history=[
            {"role": "user", "content": "Olá"},
            {"role": "assistant", "content": "Olá! 😊 Como posso te ajudar?"},
            {
                "role": "user",
                "content": "Olá boa tarde pode me manda os modelos disponiveis por favor 13 de 128 GB",
            },
            {
                "role": "assistant",
                "content": (
                    "Boa tarde! Temos disponível 1 iPhone 13 seminovo de 128GB, "
                    "cor Estelar, com 100% de saúde da bateria, por R$ 1.800 😊"
                ),
            },
            {"role": "user", "content": "pode me mandar foto dele por favor"},
            {
                "role": "assistant",
                "content": "Claro! Seguem as fotos do IPHONE 13 128GB ESTELAR.",
            },
        ],
    )

    assert decision.handoff is False
    assert "Parcelamento do iPhone 13 128 GB" in decision.reply
    assert "Preço à vista: R$ 1.800,00" in decision.reply
    assert all(f"{count}x de" in decision.reply for count in range(1, 19))

    selected = await agent.respond("e quanto sai o valor dele em 8 vezes", history=[
        {"role": "assistant", "content": (
            "iPhone 13 preto 128 GB, bateria 90%, R$ 1.700,00\n"
            "iPhone 13 Estelar 128 GB, bateria 100%, R$ 1.800,00"
        )},
        {"role": "user", "content": "Quero o 13 de 128 GB preto"},
        {"role": "assistant", "content": "Tudo certo, podemos combinar a retirada."},
    ])
    assert "Preço à vista: R$ 1.700,00" in selected.reply
    assert "R$ 1.800,00" not in selected.reply

    offered = await agent.respond("e quanto sai o valor dele em 8 vezes", history=[
        {"role": "assistant", "content": "iPhone 13 Estelar 128 GB, bateria 100%, R$ 1.800,00"},
        {"role": "user", "content": "Quero o 13 de 128 GB"},
        {"role": "assistant", "content": "Tudo certo, podemos combinar a retirada."},
    ])
    assert "Preço à vista: R$ 1.800,00" in offered.reply
    assert "R$ 1.700,00" not in offered.reply

@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["\nCom juros já", ""])
async def test_installment_count_after_unavailable_model_list(tmp_path, suffix):
    cache, settings = build_cache(tmp_path)
    cache.sealed_cache.items = []
    cache.items = [
        InventoryItem(
            external_id=name, name=name, category="Celular", capacity="256 GB",
            color=color, condition="seminovo", availability="Disponível", quantity=1,
            price_brl=price, battery_health=89, source="mercado_phone",
            search_text=f"{name} {color} 256 gb seminovo",
        )
        for name, color, price in [
            ("IPHONE 16 PLUS", "Ultramarino", 4060),
            ("IPHONE 16 PRO MAX", "Titânio Deserto", 4900),
        ]
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    request = "Vocês tem o 17 pro max?"
    offer = await agent.respond(request, history=[])
    assert "IPHONE 16 PRO MAX" in offer.reply
    decision = await agent.respond(
        "Esse 16 pro max parcela até quantas?" + suffix,
        history=[{"role": "user", "content": request}, {"role": "assistant", "content": offer.reply}],
    )
    assert not decision.handoff and not decision.image_urls
    assert "16 PRO MAX" in decision.reply.upper()
    assert "4.900,00" in decision.reply and "4.060,00" not in decision.reply
    assert [s.split("x de")[0] for s in decision.reply.splitlines() if "x de R$" in s] == [
        str(i) for i in range(1, 19)
    ]

@pytest.mark.asyncio
@pytest.mark.parametrize("request_text", ["Faça uma simulação de 12 x", "Simula em 12x", "Simula em 12 vezes"])
async def test_spaced_simulation_after_payment_methods(tmp_path, request_text):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id=product_id, name=name, category="Celular", capacity=capacity,
            color=color, condition="seminovo", availability="Disponível", quantity=1,
            price_brl=price, battery_health=battery, source="mercado_phone",
            search_text=f"{name} {color} {capacity} seminovo",
        )
        for product_id, name, capacity, color, price, battery in [
            ("max", "IPHONE 16 PRO MAX", "256 GB", "Titânio Deserto", 4900, 89),
            ("base", "IPHONE 16", "128 GB", "Preto", 4140, 93),
        ]
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = []

    async def turn(text):
        decision = await agent.respond(text, history=history[-12:])
        history.extend([
            {"role": "user", "content": text},
            {"role": "assistant", "content": decision.reply},
        ])
        return decision

    await turn(
        "Bom dia, tudo bem?\nQual valor do iPhone 16 pro 256gb\nE qual a saúde da bateria dele?"
    )
    await turn("E o 16 pro max ?")
    await turn("E no cartão quais as formas de pagamento ?")
    decision = await turn(request_text)
    assert not decision.handoff and not decision.image_urls
    assert "16 PRO MAX" in decision.reply.upper()
    assert "256" in decision.reply and "4.900,00" in decision.reply
    assert "4.140,00" not in decision.reply
    for count in range(1, 19):
        assert f"\n{count}x de R$" in decision.reply

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "first, second, followup",
    [
        (("15 PRO MAX", "256 GB", "Titânio Natural"), ("15 PRO MAX", "256 GB", "Titânio Azul"), "E o titânio azul?"),
        (("16E", "128 GB", "Preto"), ("16E", "256 GB", "Preto"), "E o de 256 GB?"),
        (("16 PLUS", "128 GB", "Rosa"), ("16 PLUS", "512 GB", "Rosa"), "E o de 512?"),
        (("13", "128 GB", "Preto"), ("13", "256 GB", "Preto"), "E o de 256gb?"),
        (("14", "128 GB", "Azul"), ("14", "128 GB", "Roxo"), "E o roxo?"),
        (("15 PRO", "256 GB", "Preto"), ("15 PRO", "512 GB", "Branco"), "E o branco de 512gb?"),
        (("14 PLUS", "128 GB", "Azul"), ("14 PRO", "256 GB", "Roxo"), "E o 14 pro?"),
        (("15", "128 GB", "Rosa"), ("16", "256 GB", "Preto"), "E o 16?"),
        (("13 PRO MAX", "512 GB", "Grafite"), ("13 PRO MAX", "1 TB", "Grafite"), "E o de 1TB?"),
        (("15", "128 GB", "Rosa"), ("15", "128 GB", "Preto"), "E o iPhone 15 preto?"),
    ],
)
async def test_variant_switch(tmp_path, first, second, followup):
    cache, settings = build_cache(tmp_path)
    cache.items = [
        InventoryItem(
            external_id=product_id, name=name, category="Celular", capacity=capacity,
            color=color, condition="seminovo", availability="Disponível", quantity=1,
            price_brl=price, battery_health=battery, source="mercado_phone",
            search_text=f"{name} {color} {capacity} seminovo",
        )
        for product_id, name, capacity, color, price, battery in [
            ("old", f"IPHONE {first[0]}", *first[1:], 3200, 90),
            ("new", f"IPHONE {second[0]}", *second[1:], 3990, 91),
        ]
    ]
    if first[0] == second[0]:
        other_capacity = "64 GB" if first[1] == second[1] else second[1]
        other_color = second[2] if first[1] == second[1] else "Verde"
        cache.items.insert(0, cache.items[-1].model_copy(update={
            "external_id": "other", "capacity": other_capacity, "color": other_color,
            "price_brl": 2900, "search_text": f"iphone {second[0]} {other_capacity} {other_color} seminovo",
        }))
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = []

    async def turn(text):
        decision = await agent.respond(text, history=history[-12:])
        history.extend([
            {"role": "user", "content": text},
            {"role": "assistant", "content": decision.reply},
        ])
        return decision

    initial = await turn(f"Tem iPhone {first[0]} {first[1]} {first[2]} seminovo?")
    if first[0] == "14":
        missing = await agent.respond("E o de 512 GB?", history=history)
        assert "3.200,00" not in missing.reply and "3.990,00" not in missing.reply
        assert "512" in missing.reply
        unavailable = await agent.respond("Simula em 12x", history=[
            *history, {"role": "user", "content": "E o de 512 GB?"},
            {"role": "assistant", "content": missing.reply},
        ])
        assert "12x de R$" not in unavailable.reply
    offer = await turn(followup)
    await turn("E no cartão quais as formas de pagamento?")
    result = await turn("Simula em 12x")
    assert "2.900,00" not in offer.reply and "2.900,00" not in result.reply
    assert "3.200,00" in initial.reply
    assert "3.990,00" in offer.reply and "3.200,00" not in offer.reply
    assert "3.990,00" in result.reply and "3.200,00" not in result.reply
    assert not result.handoff and not result.image_urls
    for count in range(1, 19):
        assert f"\n{count}x de R$" in result.reply


@pytest.mark.asyncio
async def test_same_price_iphone_simulation_during_recess(tmp_path, monkeypatch):
    monkeypatch.setattr("app.agent._office_recess", lambda: True)
    cache, settings = build_cache(tmp_path)
    cache.sealed_cache.items = []
    cache.items = [
        InventoryItem(
            external_id=f"unit-{i}", name="iPhone 14", category="Celular",
            capacity="128 GB", color="Meia-noite", condition="seminovo",
            availability="Disponível", quantity=1, price_brl=2080,
            battery_health=battery, source="mercado_phone",
            search_text=f"iphone 14 meia noite 128 gb seminovo bateria {battery}",
        )
        for i, battery in enumerate((94, 92, 94))
    ]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = []

    async def turn(text):
        decision = await agent.respond(text, history=history.copy())
        history.extend([
            {"role": "user", "content": text},
            {"role": "assistant", "content": decision.reply},
        ])
        return decision

    await turn("Vi o iPhone 14 no Instagram, qual o preço?")
    await turn("Esse preço é parcelado? Ou no Pix")
    quote = await turn("E no parcelado ficaria quantos?")
    assert "18x de R$" in quote.reply
    assert "2.080" in quote.reply and "04/01" in quote.reply
    assert not quote.handoff

    # Recover an ongoing conversation started before the fix.
    options = (
        "• iPhone 14 — Meia-noite — 128 GB — bateria 94% — R$ 2.080,00\n"
        "• iPhone 14 — Meia-noite — 128 GB — bateria 94% — R$ 2.080,00\n"
        "Qual delas você quer simular?"
    )
    for selection in ("94%", "Simular o parcelamento", "Primeira opção"):
        recovered = await agent.respond(
            selection, history=[*history[:-1], {"role": "assistant", "content": options}]
        )
        assert "18x de R$" in recovered.reply, (selection, recovered.reply)
        assert not recovered.handoff

    # A fourth price outside the three displayed rows must still block
    # automatic simulation, even if the batteries and model are identical.
    cache.items.append(cache.items[0].model_copy(update={"external_id": "other", "price_brl": 2190}))
    mixed = await cache.simulate_all_installments("iPhone 14 128 GB seminovo")
    assert mixed.get("ambiguo") and not mixed["encontrado"]

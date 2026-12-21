from __future__ import annotations

import time

import pytest

from app.adapters.catalog_cache import StoreCatalogCache
from app.agent import AgentService
from app.agent_rules.catalog_formatting import _format_available_products
from app.agent_rules.payments import _extract_entry_amount, _is_entry_amount_reply, _percentage_entry_request
from app.faq import FAQStore
from app.installments import (
    format_brl,
    format_installment_rates,
    format_installment_table,
    simulate_installment_table_with_entry,
    simulate_installment_with_entry,
)
from app.config import Settings
from app.schemas import InventoryItem


def product() -> InventoryItem:
    return InventoryItem(
        external_id="sheet:iphone-17",
        name="iPhone 17",
        capacity="256 GB",
        price_brl=5700.0,
        condition="novo lacrado",
        source="google_sheets",
        search_text="iphone 17 256 gb novo lacrado",
    )


def test_entry_is_subtracted_before_all_installments_are_calculated():
    result = simulate_installment_table_with_entry(product(), 1000.0)

    assert result["encontrado"] is True
    assert result["preco_total_brl"] == 5700.0
    assert result["entrada_avista_brl"] == 1000.0
    assert result["saldo_restante_brl"] == 4700.0
    assert len(result["parcelas"]) == 18
    assert result["parcelas"][-1]["valor_parcela_brl"] == 323.16

    message = format_installment_table(result)
    assert "Preço total: R$ 5.700,00" in message
    assert "Entrada à vista: R$ 1.000,00" in message
    assert "Saldo restante para parcelar: R$ 4.700,00" in message


def test_entry_equal_to_or_above_product_price_is_rejected():
    assert simulate_installment_table_with_entry(product(), 5700.0)["encontrado"] is False
    assert simulate_installment_with_entry(product(), 5800.0, 12)["encontrado"] is False


class FakeMercadoClient:
    def __init__(self, items=None):
        self.items = list(items) if items is not None else []

    async def fetch_all_inventory(self):
        return self.items


def test_avista_requires_entry_context():
    assert _extract_entry_amount("2120 avista ou parcelado em 4x?") is None
    assert _extract_entry_amount("entrada avista de 1100") == 1100
    assert _extract_entry_amount("pagando 1100 avista e parcelando 1020 em 4x") == 1100


def test_entry_reply_requires_the_last_assistant_question():
    prompt = {"role": "assistant", "content": "Qual o valor da entrada?"}
    assert _is_entry_amount_reply("500", [prompt])
    assert not _is_entry_amount_reply("500", [{"role": "user", "content": prompt["content"]}])
    for question in ("Qual seu orçamento?", "Quantos GB?", "Em quantas parcelas?"):
        assert not _is_entry_amount_reply("128", [prompt, {"role": "assistant", "content": question}])
    for message in ("12x", "128 GB", "iPhone 14", "1100 ou 1200", "cinco parcelas",
                    "quinhentos ou seiscentos", "cento", "vinte e trinta"):
        assert not _is_entry_amount_reply(message, [prompt])
    assert not _is_entry_amount_reply("quinhentos", [])
    assert _extract_entry_amount("posso dar uma entrada e parcelar?") is None
    assert _extract_entry_amount("entrada de um iPhone 13") is None
    assert _extract_entry_amount("entrada de dois aparelhos e parcelar o resto") is None
    for percent in ("cinquenta por cento", "vinte e cinco porcento", "50%", "50 por cento"):
        assert _extract_entry_amount(f"entrada de {percent} e parcelar o restante") is None


@pytest.mark.parametrize(("message", "expected"), [
    ("oitocentos e vinte e três reais de entrada", 823),
    ("entrada de dois mil trezentos e dezessete", 2317),
    ("mil e cinco no pix e parcelar o resto", 1005),
    ("entrada de vinte e três mil e cem", 23100),
])
def test_spoken_entry_in_payment_request(message, expected):
    assert _extract_entry_amount(message) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "entry"), [
    ("1100 avista e parcelar o resto no cartão até umas 3 ou 4 x", 1100),
    ("1100", 1100),
    ("1.100", 1100),
    ("R$ 1.100,00", 1100),
    ("1100 reais", 1100),
    ("1k", 1000),
    ("1K", 1000),
    ("1,5k", 1500),
    ("1.5k", 1500),
    ("R$ 1,5K", 1500),
    ("1,25 K reais", 1250),
    ("1.5K de entrada e parcelar o restante em 4x", 1500),
    ("1k no pix e parcelar o restante", 1000),
    ("mil e meio", 1500),
    ("um mil e meio de entrada", 1500),
    ("mil e cem", 1100),
    ("quinhentos", 500),
    ("mil cento e cinquenta", 1150),
    ("cento e vinte e três reais", 123),
    ("noventa e nove", 99),
    ("sete", 7),
    ("um", 1),
    ("R$ mil e noventa e três", 1093),
    ("dezesseis", 16),
    ("50%", 1060),
    ("um terço", 706.67),
    ("um terço do valor", 706.67),
    ("1/3", 706.67),
    ("um quarto", 530),
    ("1 / 4", 530),
    ("dois terços", 1413.33),
    ("2/3 de entrada", 1413.33),
    ("três quartos", 1590),
    ("entrada de 3/4 e parcelar o saldo", 1590),
    ("um quinto", 424),
    ("cinco oitavos", 1325),
    ("sete doze avos", 1236.67),
    ("1/2", 1060),
    ("metade", 1060),
    ("meio a meio", 1060),
    ("A metade!", 1060),
    ("Metade de entrada", 1060),
    ("meio a meio e parcelar o restante", 1060),
    ("cinquenta por cento", 1060),
    ("trinta e três por cento", 699.60),
    ("12,5 %", 265),
    ("25 por cento de entrada", 530),
    ("entrada de quarenta porcento e parcelar o restante em 4x", 848),
    ("30% no Pix e parcelar o resto", 636),
    ("iPhone 14 Plus 128 GB com 20% de entrada em 12x", 424),
])
async def test_avista_entry_before_card_balance(tmp_path, message, entry):
    item = InventoryItem(
        external_id="mercado:14-plus",
        name="iPhone 14 Plus",
        capacity="128 GB",
        color="Roxo",
        price_brl=2120,
        condition="seminovo",
        availability="Disponível para venda",
        quantity=1,
        source="mercado_phone",
        category="Celular",
        search_text="iphone 14 plus 128 gb roxo seminovo",
    )
    settings = Settings(mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        FakeMercadoClient([item]), settings, cache_path=tmp_path / "inventory.json"
    )
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    decision = await agent.respond(
        message,
        history=[
            {
                "role": "user",
                "content": "Oie Consegue falazer o mesmo preço se pagar um pouco avista e parcelar o resto",
            },
            {
                "role": "assistant",
                "content": (
                    "O iPhone 14 Plus 128 GB roxo seminovo está disponível por R$ 2.120 à vista. "
                    "Dá para pagar uma parte à vista e parcelar o restante, mas o saldo no cartão "
                    "tem a taxa da máquina, então o total pode mudar. Quanto pretende dar de entrada?"
                ),
            },
        ],
    )
    assert not decision.handoff
    assert not decision.product_references and not decision.image_urls
    assert "14 PLUS" in decision.reply.upper()
    assert f"Entrada à vista: {format_brl(entry)}" in decision.reply
    assert f"Saldo restante para parcelar: {format_brl(2120 - entry)}" in decision.reply
    if entry == 1100:
        assert "3x de R$ 364,65" in decision.reply
        assert "4x de R$ 275,85" in decision.reply
    assert all(f"\n{i}x de R$" in decision.reply for i in range(1, 19))
    if entry == 1060:
        assert "Simulação com 50% de entrada" in decision.reply
    assert decision.reply.endswith(
        format_installment_table(simulate_installment_table_with_entry(item, entry))
    )


def test_k_requires_entry_context():
    assert _extract_entry_amount("entrada de 2,5K") == 2500
    assert _extract_entry_amount("entrada de 1.5k") == 1500
    assert _extract_entry_amount("entrada de 1kg") is None
    assert _extract_entry_amount("tenho até 2k para comprar") is None
    assert not _is_entry_amount_reply("1k", [{"role": "assistant", "content": "Qual seu orçamento?"}])
    prompt = [{"role": "assistant", "content": "Quanto pretende dar de entrada?"}]
    for value in ("1kg", "1k ou 2k", "1k%", "4K 60fps"):
        assert not _is_entry_amount_reply(value, prompt)


def test_percentage_needs_entry_context():
    prompt = [{"role": "assistant", "content": "Quanto pretende dar de entrada?"}]
    assert _percentage_entry_request("50%", []) is None
    for message in ("1/3", "um quarto", "dois terços"):
        assert _percentage_entry_request(message, []) is None
        assert _extract_entry_amount(f"entrada de {message}") is None
    for message in ("1/3/2027", "1/3 de desconto", "um quarto de hora", "1/3 da bateria"):
        assert _percentage_entry_request(message, prompt) is None
    for answer in ("metade", "meio a meio"):
        assert _percentage_entry_request(answer, []) is None
        assert _percentage_entry_request(answer, [{"role": "assistant", "content": "Em quantas vezes?"}]) is None
    for other in ("metade da entrada", "meio a meio em dois cartões", "metade de desconto"):
        assert _percentage_entry_request(other, prompt) is None
    for message in ("94% de bateria", "50% de desconto", "5% de juros", "20% ou 30%"):
        assert _percentage_entry_request(message, prompt) is None


@pytest.mark.asyncio
async def test_percentage_entry_resumes_on_model_and_rounds_once(tmp_path):
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    sealed = FakeSealedCache()
    sealed.items = [product().model_copy(update={"price_brl": 5700.01})]
    cache = StoreCatalogCache(
        FakeMercadoClient(), settings, cache_path=tmp_path / "inventory.json", sealed_cache=sealed
    )
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    for invalid in ("0%", "cem por cento", "120%", "-10%", "1/0", "0/3", "4/3", "dois meios"):
        decision = await agent.respond(f"entrada de {invalid}")
        assert "menos de 100%" in decision.reply
        assert "18x de" not in decision.reply
    request = "50% de entrada"
    prompt = await agent.respond(request)
    assert "modelo e a capacidade" in prompt.reply
    decision = await agent.respond("iPhone 17 256 GB lacrado", history=[
        {"role": "user", "content": request},
        {"role": "assistant", "content": prompt.reply},
    ])
    assert "Entrada à vista: R$ 2.850,01" in decision.reply
    assert "Saldo restante para parcelar: R$ 2.850,00" in decision.reply


@pytest.mark.asyncio
async def test_percentage_entry_unit_choice_and_competing_intents(tmp_path):
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    items = [
        InventoryItem(
            external_id=f"mercado:{battery}", name="iPhone 14", capacity="128 GB",
            battery_health=battery, price_brl=price, condition="seminovo",
            availability="Disponível para venda", quantity=1, source="mercado_phone",
            category="Celular", search_text="iphone 14 128 gb seminovo",
        )
        for battery, price in [(85, 2000), (95, 2200)]
    ]
    cache = StoreCatalogCache(FakeMercadoClient(items), settings, cache_path=tmp_path / "inventory.json")
    cache.items = items
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    request = "iPhone 14 128 GB com 30% de entrada"
    offer = await agent.respond(request)
    assert "Qual delas" in offer.reply
    choice = await agent.respond("o de bateria 95%", history=[
        {"role": "user", "content": request}, {"role": "assistant", "content": offer.reply}
    ])
    assert "Saldo restante para parcelar: R$ 1.540,00" in choice.reply
    assert "18x de" in choice.reply
    request = "iPhone 14 128 GB com um terço de entrada"
    offer = await agent.respond(request)
    choice = await agent.respond("o de bateria 95%", history=[
        {"role": "user", "content": request}, {"role": "assistant", "content": offer.reply}
    ])
    assert "Saldo restante para parcelar: R$ 1.466,67" in choice.reply
    for message in ("entrada de 20% ou 30%", "Como fica o iPhone 17 256 GB com 20% ou 30% de entrada?",
                    "entrada de 1/3 ou um quarto", "entrada de dois terços ou 50%"):
        reply = await agent.respond(message)
        assert "Qual percentual" in reply.reply
    trade = await agent.respond("Quero trocar meu iPhone 13 por um iPhone 17 256 GB com 30% de entrada")
    assert "avalia" in trade.reply.lower()


class FakeSealedCache:
    def __init__(self):
        self.items = [product()]

    async def search(self, query: str, limit: int = 5):
        return self.items[:limit]

    async def get(self, product_id: str):
        return next((item for item in self.items if item.external_id == product_id), None)


@pytest.mark.asyncio
async def test_pix_entry_followups_keep_the_quoted_sealed_iphone(tmp_path):
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    sealed = FakeSealedCache()
    sealed.items = [
        product().model_copy(
            update={
                "name": "iPhone 17 Pro Max",
                "color": "Laranja-cósmico | Azul-intenso | Prateado",
                "price_brl": 7900.0,
                "search_text": "iphone 17 pro max 256 gb novo lacrado prateado",
            }
        )
    ]
    cache = StoreCatalogCache(
        FakeMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=sealed,
    )
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = []

    async def send(message):
        decision = await agent.respond(message, history=history)
        history.extend(
            [
                {"role": "user", "content": message},
                {"role": "assistant", "content": decision.reply},
            ]
        )
        assert not decision.handoff
        return decision.reply

    quote = await send("Quais o valores do iPhone 17 pro max novo e seminovo")
    assert "R$ 7.900,00" in quote
    assert "não localizei uma unidade seminova" in quote

    first_simulation = await send(
        "Consegue simular se eu der 3mil no pix quanto ficaria o resto parcelado?"
    )
    assert "Entrada à vista: R$ 3.000,00" in first_simulation
    assert "Saldo restante para parcelar: R$ 4.900,00" in first_simulation

    fees = await send("E no crédito tem taxas?")
    assert "taxa" in fees
    assert "Qual modelo" not in fees

    simulation = await send("Prateado\n3mil no pix e o restante parcelado em 12x")
    assert "Saldo restante para parcelar: R$ 4.900,00" in simulation
    assert "12x de R$ 475,08" in simulation

    policy = await send(
        "Mas não pode dar um tanto de dinheiro no pix e o restante parcelar no cartão de crédito?"
    )
    assert "pagar uma parte à vista no PIX" in policy
    assert "parcelar o saldo no cartão de crédito" in policy


@pytest.mark.asyncio
async def test_agent_returns_remaining_balance_simulation(tmp_path):
    settings = Settings(
        google_sheets_enabled=True,
        mercado_cache_ttl_seconds=60,
    )
    cache = StoreCatalogCache(
        FakeMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=FakeSealedCache(),
    )
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Quero dar uma entrada à vista de R$ 1.000 e parcelar o restante",
        history=[
            {
                "role": "assistant",
                "content": "O iPhone 17 256 GB novo lacrado custa R$ 5.700.",
            }
        ],
    )

    assert decision.handoff is False
    assert "Preço total: R$ 5.700,00" in decision.reply
    assert "Entrada à vista: R$ 1.000,00" in decision.reply
    assert "Saldo restante para parcelar: R$ 4.700,00" in decision.reply
    assert "18x de R$ 323,16" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("resume_after_rate_reply", [False, True])
async def test_spoken_entry_and_interest_question_keep_confirmed_sealed_unit(
    tmp_path, resume_after_rate_reply
):
    item = InventoryItem(
        external_id="mercado:iphone-16e-black",
        name="iPhone 16E",
        capacity="128 GB",
        color="Preto",
        price_brl=3000.0,
        condition="novo lacrado",
        availability="Disponível para venda",
        quantity=1,
        source="mercado_phone",
        category="Celular",
        search_text="iphone 16e 128 gb preto novo lacrado",
    )
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        FakeMercadoClient([item]),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "E lacrado?"},
        {
            "role": "assistant",
            "content": "Sim, temos o iPhone 16E de 128 GB preto novo lacrado, à pronta entrega.",
        },
        {"role": "user", "content": "Ok"},
        {
            "role": "assistant",
            "content": "Perfeito! Confirmei que o iPhone 16E 128 GB preto lacrado está à pronta entrega.",
        },
    ]
    request = "Se eu te der mil e duzentos de entrada, você me parcela em quantas sem juros?"
    if resume_after_rate_reply:
        history.extend(
            [
                {"role": "user", "content": request},
                {"role": "assistant", "content": format_installment_rates(ask_for_model=False)},
            ]
        )
        request = "Blz"

    decision = await agent.respond(request, history=history)

    assert decision.handoff is False
    assert "Parcelamento do iPhone 16E 128 GB" in decision.reply
    assert "Preço total: R$ 3.000,00" in decision.reply
    assert "Entrada à vista: R$ 1.200,00" in decision.reply
    assert "Saldo restante para parcelar: R$ 1.800,00" in decision.reply
    assert "18x de" in decision.reply
    if not resume_after_rate_reply:
        assert "Não há parcelamento sem juros" in decision.reply


@pytest.mark.asyncio
async def test_agent_returns_full_entry_comparison_table_when_quantity_is_requested(tmp_path):
    settings = Settings(
        google_sheets_enabled=True,
        mercado_cache_ttl_seconds=60,
    )
    cache = StoreCatalogCache(
        FakeMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
        sealed_cache=FakeSealedCache(),
    )
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Quero dar uma entrada à vista de R$ 1.000 e parcelar o restante em 12x",
        history=[
            {
                "role": "assistant",
                "content": "O iPhone 17 256 GB novo lacrado custa R$ 5.700.",
            }
        ],
    )

    assert decision.handoff is False
    assert "1x de" in decision.reply
    assert "12x de" in decision.reply
    assert "18x de" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("price_brl", "price_label", "message", "entry_label", "balance_label", "expected_installments"),
    [
        (
            2840.0,
            "2.840",
            "Eu dando mil de entrada, parcelando o restante no cartão ficaria quanto de 4 ou 5x?",
            "1.000",
            "1.840",
            ("4x de R$ 497,62", "5x de R$ 401,40"),
        ),
        (
            6000.0,
            "6.000",
            "O preço fica seis mil e eu quero pagar dois mil de entrada, "
            "parcelando o restante no cartão em 4x.",
            "2.000",
            "4.000",
            ("4x de R$ 1.081,78",),
        ),
    ],
)
async def test_spoken_entry_uses_amount_adjacent_to_entry_marker(
    tmp_path,
    price_brl,
    price_label,
    message,
    entry_label,
    balance_label,
    expected_installments,
):
    item = InventoryItem(
        external_id="mercado:iphone-13-pro-max-blue-sierra",
        name="iPhone 13 Pro Max",
        capacity="128 GB",
        price_brl=price_brl,
        condition="seminovo",
        availability="Disponível para venda",
        quantity=1,
        source="mercado_phone",
        category="Celular",
        search_text="iphone 13 pro max 128 gb azul sierra seminovo",
    )
    settings = Settings(
        google_sheets_enabled=True,
        mercado_cache_ttl_seconds=60,
    )
    cache = StoreCatalogCache(
        FakeMercadoClient([item]),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {
            "role": "user",
            "content": "O valor seria esse certo? Mas está disponível?",
        },
        {
            "role": "assistant",
            "content": (
                "No catálogo, o iPhone 13 Pro Max 128 GB Azul Sierra seminovo está "
                f"por R$ {price_label} e consta como disponível para venda. 😊"
            ),
        },
    ]

    decision = await agent.respond(
        message,
        history=history,
    )

    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert f"Preço total: R$ {price_label},00" in decision.reply
    assert f"Entrada à vista: R$ {entry_label},00" in decision.reply
    assert f"Saldo restante para parcelar: R$ {balance_label},00" in decision.reply
    for expected in expected_installments:
        assert expected in decision.reply
    if price_brl == 2840.0:
        assert "4x de R$ 768,07" not in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("available", [True, False])
async def test_catalog_screenshot_cash_entry_keeps_installment_intent(tmp_path, available):
    item = InventoryItem(
        external_id="mercado:iphone-16-pro-max",
        name="iPhone 16 Pro Max",
        capacity="256 GB",
        color="Titânio-deserto",
        condition="seminovo",
        battery_health=89,
        price_brl=5170,
        availability="Disponível para venda",
        quantity=1,
        category="Celular",
        source="mercado_phone",
        search_text="iphone 16 pro max 256 gb titanio deserto seminovo",
    )
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        FakeMercadoClient([item] if available else []),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    decision = await agent.respond(
        "Queria ver sobre esse iPhone\n"
        "2000 mil de entrada\n"
        "Em quantas vezes consegue fazer sem juros",
        history=[{"role": "user", "content": "Boa tarde tudo bem?"}],
        image_description=(
            "Anúncio do iPhone 16 Pro Max 256 GB Titânio-deserto, "
            "bateria 89%, preço à vista R$ 5.170,00 ou 18x de R$ 355,47."
        ),
    )

    assert "lista de avaliação" not in decision.reply.lower()
    assert "Não há parcelamento sem juros" in decision.reply
    if available:
        assert "Entrada à vista: R$ 2.000,00" in decision.reply
        assert "Saldo restante para parcelar: R$ 3.170,00" in decision.reply
    else:
        assert "confirmar o preço atual do iPhone 16 pro max 256 GB" in decision.reply
        assert "R$ 5.170,00" not in decision.reply


def test_faq_allows_payment_with_multiple_cards():
    faq = FAQStore("data/faq.yaml")

    assert "mais de um cartão" in faq.get("pagamento")
    assert "mais de um cartão" in faq.get("cartões")


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [None, 12])
async def test_pix_entry_compares_all_available_units_before_customer_selects(tmp_path, count):
    items = [
        InventoryItem(
            external_id=f"mercado:test-{index}",
            name="iPhone 15 Pro Max",
            capacity="256 GB",
            color=color,
            battery_health=battery,
            price_brl=price,
            condition="seminovo",
            availability="Disponível para venda",
            quantity=1,
            source="mercado_phone",
            category="Celular",
            search_text=f"iphone 15 pro max 256 gb {color} seminovo",
        )
        for index, (color, battery, price) in enumerate(
            [("Titânio Azul", 81, 3550), ("Titânio Preto", 89, 4150),
             ("Titânio Preto", 83, 3850), ("Titânio Preto", 83, 3750),
             ("Titânio Branco", 90, 4200)]
        )
    ]
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        FakeMercadoClient(items), settings, cache_path=tmp_path / "inventory.json"
    )
    cache.items = items
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)

    question = "tem 15 pro max?"
    offer = await agent.respond(question)
    assert all(f"R$ {price}" in offer.reply for price in ("3.550", "4.150", "3.850", "3.750", "4.200"))
    # The white unit sold after the quote. Only the current inventory is valid.
    cache.items = items[:-1]
    history = [
        {"role": "user", "content": question},
        {"role": "assistant", "content": offer.reply},
    ]
    request = "tô com 2000 no pix\ne queria parcelar o resto"
    request += f" em {count}x" if count else "\ntem como?"
    decision = await agent.respond(request, history=history)

    assert not decision.handoff
    assert "R$ 2.000,00 no Pix" in decision.reply
    assert "cartão" in decision.reply
    for item in items[:-1]:
        expected = simulate_installment_with_entry(item, 2000, count or 18)
        option = next(line for line in decision.reply.splitlines()
                      if format_brl(item.price_brl) in line)
        assert item.color.casefold() in option.casefold()
        assert f"{item.battery_health:g}%" in option
        assert format_brl(expected["saldo_restante_brl"]) in option
        assert f"{count or 18}x de {format_brl(expected['valor_parcela_brl'])}" in option
    assert "R$ 4.200,00" not in decision.reply
    assert not decision.image_urls


@pytest.mark.asyncio
@pytest.mark.parametrize("separator", [" | ", " / ", ", "])
@pytest.mark.parametrize("compare_conditions", [False, True])
async def test_pix_entry_keeps_quoted_sealed_colors_across_separators(
    tmp_path, separator, compare_conditions
):
    name = "iPhone 17 Pro"
    used = InventoryItem(
        external_id="mercado:used-17-pro",
        name=name,
        capacity="256 GB",
        condition="seminovo",
        color="Prateado",
        battery_health=94,
        price_brl=6200,
        availability="Disponível para venda",
        quantity=1,
        source="mercado_phone",
        category="Celular",
        search_text="iphone 17 pro 256 gb prateado seminovo",
    )
    sealed = FakeSealedCache()
    options = ["Laranja-cósmico", "Azul-intenso", "Prateado"]
    quoted_item = product().model_copy(update={
        "name": name,
        "external_id": "sheet:17-pro-quoted",
        "colors": separator.join(options),
        "price_brl": 7700,
        "search_text": "iphone 17 pro 256 gb novo lacrado laranja cosmico azul intenso prateado",
    })
    sealed.items = [quoted_item]
    settings = Settings(google_sheets_enabled=True, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        FakeMercadoClient([used]), settings, cache_path=tmp_path / "inventory.json",
        sealed_cache=sealed,
    )
    cache.items = [used]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    question = "Quais os valores do iPhone 17 Pro"
    if compare_conditions:
        question += " novo lacrado e seminovo"
    question += "?"
    quote = await agent.respond(question)
    assert separator.join(options) in quote.reply
    assert "R$ 7.700,00" in quote.reply
    assert "R$ 6.200,00" in quote.reply
    # The sheet is refreshed between the quote and the follow-up. There is
    # still an intersection, but the order and punctuation are different.
    sealed.items = [
        quoted_item.model_copy(update={"colors": "Prateado | Azul intenso"}),
        quoted_item.model_copy(update={
            "external_id": "sheet:17-pro-unquoted",
            "colors": "Azul | Branco",
            "price_brl": 8100,
        }),
    ]
    history = [
        {"role": "user", "content": question},
        {"role": "assistant", "content": quote.reply},
    ]
    decision = await agent.respond(
        "Tenho 2000 no Pix e quero parcelar o resto em 12x", history=history
    )

    assert not decision.handoff
    assert "R$ 2.000,00 no Pix" in decision.reply
    assert "R$ 6.200,00" in decision.reply
    sealed_line = next(
        (line for line in decision.reply.splitlines() if "R$ 7.700,00" in line), ""
    )
    assert "por encomenda" in sealed_line, decision.reply
    assert "Prateado" in sealed_line and "Azul intenso" in sealed_line
    assert "Laranja" not in sealed_line
    assert "saldo de R$ 5.700,00 em 12x" in sealed_line
    assert "R$ 8.100,00" not in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("quantity", [2, 3])
async def test_pix_entry_keeps_grouped_color_without_adding_unquoted_color(tmp_path, quantity):
    def item(color, price, quantity=1):
        return InventoryItem(
            external_id=f"mercado:iphone-13-{color}",
            name="iPhone 13",
            capacity="128 GB",
            condition="seminovo",
            color=color,
            battery_health=91,
            price_brl=price,
            availability="Disponível para venda",
            quantity=quantity,
            source="mercado_phone",
            category="Celular",
            search_text=f"iphone 13 128 gb {color} seminovo",
        )

    quoted = [item("Preto", 2450, quantity), item("Branco", 2500)]
    settings = Settings(google_sheets_enabled=False, mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(
        FakeMercadoClient(quoted), settings, cache_path=tmp_path / "inventory.json"
    )
    cache.items = quoted
    cache.last_refresh = time.time()
    quote = _format_available_products(await cache.list_available_products())
    assert f"Preto - 128 GB - SEMINOVO - {quantity} unidades" in quote
    cache.items = [*quoted, item("Azul", 2550)]
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    decision = await agent.respond(
        "Tenho 2000 no Pix e quero parcelar o resto em 12x",
        history=[
            {"role": "user", "content": "Quais iPhones 13 vocês têm?"},
            {"role": "assistant", "content": quote},
        ],
    )
    assert not decision.handoff
    assert "Preto" in decision.reply, decision.reply
    assert "Branco" in decision.reply
    assert "saldo de R$ 450,00 em 12x" in decision.reply
    assert "Azul" not in decision.reply
    assert "R$ 2.550,00" not in decision.reply

@pytest.mark.asyncio
async def test_half_pix_and_credit_uses_only_card_balance_after_service_followup(tmp_path):
    item = InventoryItem(
        external_id="mercado:iphone-15-plus",
        name="iPhone 15 Plus",
        capacity="128 GB",
        color="Preto",
        battery_health=93,
        price_brl=2840.0,
        condition="seminovo",
        quantity=1,
        availability="Disponível para venda",
        source="mercado_phone",
        category="Celular",
        search_text="iphone 15 plus preto 128 gb seminovo",
    )
    settings = Settings(google_sheets_enabled=False)
    cache = StoreCatalogCache(
        FakeMercadoClient([item]), settings, cache_path=tmp_path / "inventory.json"
    )
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "Vi o anúncio de um 15 plus preto. Queria mais informações"},
        {
            "role": "assistant",
            "content": "Temos o iPhone 15 Plus preto seminovo, 128GB, com 93% de saúde da bateria, "
            "por R$ 2.840. Está disponível para venda. O que gostaria de saber sobre ele?",
        },
        {"role": "user", "content": "Ele teve alguma peça trocada já?"},
        {"role": "assistant", "content": "Vou encaminhar sua dúvida para um atendente confirmar."},
        {"role": "assistant", "content": "Todas as peças originais. Tudo funcionando perfeitamente."},
        {"role": "assistant", "content": "Gostaria de marcar para pegar ele ainda hoje?"},
    ]
    for message in (
        "O valor de 2840,00 é para pagamento a vista apenas?\n"
        "Se for metade Pix e metade no cartão, fica o mesmo valor?",
        "Seria metade no cartão de crédito e metade no Pix. Aí ele fica o valor do parcelado? 3514,00",
    ):
        decision = await agent.respond(message, history=history)
        assert not decision.handoff
        assert "iPhone 15 Plus" in decision.reply
        assert "R$ 2.840,00" in decision.reply
        assert "Entrada no PIX: R$ 1.420,00" in decision.reply
        assert "Saldo no cartão antes dos juros: R$ 1.420,00" in decision.reply
        assert "R$ 3.514,00" not in decision.reply
        rows = [line for line in decision.reply.splitlines() if " (total com PIX " in line]
        assert [line.split("x de ", 1)[0] for line in rows] == [
            str(count) for count in range(1, 19)
        ]
        assert rows[-1] == "18x de R$ 97,63 (total com PIX R$ 3.177,43)"
        history.extend([
            {"role": "user", "content": message},
            {"role": "assistant", "content": decision.reply},
        ])

    debit = await agent.respond("Posso pagar metade no Pix e metade no cartão de débito?", history=history)
    assert "Saldo no cartão antes dos juros" not in debit.reply

    no_product = await agent.respond("Se eu pagar 50% no Pix e 50% no cartão de crédito?")
    assert "Qual aparelho você quer simular?" in no_product.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    ["quoted", "quoted_with_installment_question", "model_followup", "monthly_balance"],
)
async def test_pix_entry_preserves_requested_card_balance(tmp_path, scenario):
    item = product()
    settings = Settings(google_sheets_enabled=False)
    cache = StoreCatalogCache(
        FakeMercadoClient([item]), settings, cache_path=tmp_path / "inventory.json"
    )
    cache.items = [item]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    offer = "iPhone 17 — 256 GB — NOVO LACRADO — R$ 5.700,00"

    if scenario == "monthly_balance":
        decision = await agent.respond(
            "Com R$ 1.000 de entrada no Pix, quanto fica por mês parcelando o restante no cartão?",
            history=[{"role": "assistant", "content": offer}],
        )
        assert "Entrada à vista: R$ 1.000,00" in decision.reply
        assert "Saldo restante para parcelar: R$ 4.700,00" in decision.reply
        expected = simulate_installment_with_entry(item, 1000, 12)
        assert f"12x de {format_brl(expected['valor_parcela_brl'])}" in decision.reply
        return

    if scenario.startswith("quoted"):
        request = "Metade no Pix e metade no cartão em 12x?"
        if scenario == "quoted_with_installment_question":
            request += " Quanto fica?"
        decision = await agent.respond(
            request,
            history=[{"role": "assistant", "content": offer, "whatsapp_quote": "true"}],
        )
    else:
        request = "50% no Pix e 50% no cartão de crédito?"
        prompt = await agent.respond(request)
        assert "Qual aparelho você quer simular?" in prompt.reply
        decision = await agent.respond(
            "iPhone 17 256 GB",
            history=[
                {"role": "user", "content": request},
                {"role": "assistant", "content": prompt.reply},
            ],
        )

    assert "Entrada no PIX: R$ 2.850,00" in decision.reply
    assert "Saldo no cartão antes dos juros: R$ 2.850,00" in decision.reply
    expected = simulate_installment_with_entry(item, 2850, 12)
    assert f"12x de {format_brl(expected['valor_parcela_brl'])}" in decision.reply

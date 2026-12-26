from __future__ import annotations

import time

import pytest

from app.adapters.catalog_cache import StoreCatalogCache
from app.agent import (
    AgentService,
    CONDITION_HANDOFF_REPLY,
    TECHNICAL_ASSISTANCE_REPLY,
    _ensure_trade_in_form_before_handoff,
)
from app.config import Settings
from app.faq import FAQStore
from app.runtime import build_runtime
from app.schemas import AgentDecision, InventoryItem
from app.trade_in import (
    DOWNGRADE_EVALUATION_REPLY,
    DOWNGRADE_MODEL_QUESTION,
    NON_APPLE_TRADE_IN_REPLY,
    PARTS_BUYBACK_REPLY,
    PURCHASE_WITHOUT_TRADE_IN_REPLY,
    TRADE_IN_FORM,
    TRADE_IN_NEGOTIATION_REPLY,
    TRADE_IN_REASON,
    is_completed_trade_in_form,
    is_downgrade_request,
    is_trade_in_negotiation,
    is_trade_in_context_request,
    is_pending_trade_in_form_send_request,
    is_trade_in_request,
    is_parts_buyback_request,
    is_non_apple_trade_in_request,
    trade_in_catalog_target,
    trade_in_em_andamento,
    is_unlabeled_trade_in_form_response,
)
from app.adapters.mercado_phone import InventoryCache


@pytest.mark.asyncio
async def test_used_iphone_evaluation_question_after_greeting_sends_form(tmp_path):
    class CatalogMustNotBeQueried:
        async def fetch_all_inventory(self):
            pytest.fail("An evaluation request must not query stock")

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(CatalogMustNotBeQueried(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Olá"},
        {"role": "assistant", "content": "Olá! 😊 Como posso te ajudar?"},
    ]

    decision = await service.respond(
        "É possível fazer uma avaliação de um iPhone usado por aqui ?", history=history
    )

    assert decision.reply == TRADE_IN_FORM
    assert not decision.handoff
    assert not decision.product_references


@pytest.mark.asyncio
async def test_trade_in_profile_and_later_asking_price_stay_in_evaluation(tmp_path):
    class CatalogMustNotBeQueried:
        async def fetch_all_inventory(self):
            pytest.fail("Trade-in answers must not query stock")

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(CatalogMustNotBeQueried(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    profile = (
        "iPhone 15 rosa\nComprei novo\n128g\nTodo original\n"
        "risco na tela\nE um na lateral da camera"
    )
    history = [{"role": "assistant", "content": TRADE_IN_FORM}]
    decision = await service.respond(profile, history=history)
    assert not decision.handoff
    assert "Recebi os dados do seu iPhone" in decision.reply
    assert not decision.product_references

    # At this point the original form can be outside the recent history.
    history = [
        {"role": "user", "content": "N tem acessório\nDesbloqueado sim\nNenhuma pessa trocada"},
        {
            "role": "assistant",
            "content": (
                "Anotei: sem acessórios, desbloqueado para todas as operadoras e nenhuma "
                "peça trocada. Para concluir a avaliação, me informe se há algum defeito "
                "além dos riscos, se ainda tem garantia Apple e qual valor pretende pelo aparelho."
            ),
        },
    ]
    answers = ["N tem garantia", "N tem defeito", "Em media 2.500"]
    grouped = await service.respond("\n".join(answers), history=history)
    separate = await service.respond(
        answers[-1],
        history=[*history, *({"role": "user", "content": answer} for answer in answers[:-1])],
    )
    for decision in (grouped, separate):
        assert decision.handoff
        assert decision.handoff_reason == TRADE_IN_REASON
        assert decision.reply == TRADE_IN_NEGOTIATION_REPLY


@pytest.mark.asyncio
async def test_ipad_buyback_offer_with_offer_to_send_photos_gets_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Olá, tudo bem? 😊\n\n"
        "Gostaria de saber se vocês têm interesse na compra de um iPad Air de 13 "
        "polegadas. Estamos vendendo o aparelho por R$ 6.500.\n\n"
        "Vocês trabalham com a compra desse tipo de aparelho? "
        "Caso tenham interesse, posso enviar fotos e mais informações.\n\n"
        "Aguardo o retorno! Obrigada."
    )

    decision = await service.respond(text, history=[])

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert not decision.image_urls


def test_store_purchase_wording_does_not_reclassify_ipad_buyer():
    assert not is_trade_in_request(
        "Vocês me ajudam na compra de um iPad Air? Quero ver fotos."
    )


@pytest.mark.asyncio
async def test_buyer_conditional_interest_after_greeting_does_not_get_trade_in_form(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Boa tarde"},
        {
            "role": "assistant",
            "content": "CWB.IPHONES agradece seu contato. Como podemos ajudar?",
        },
    ]
    text = "Teria interesse em comprar um iPhone"

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False
    assert "lista de avaliação" not in decision.reply.lower()
    assert "Qual modelo de iPhone" in decision.reply
    assert decision.handoff is False


@pytest.mark.asyncio
@pytest.mark.parametrize("catalog_available", [True, False])
async def test_generic_iphone_purchase_with_exchange_sends_form_and_catalog(
    tmp_path, monkeypatch, catalog_available
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(object(), settings, cache_path=tmp_path / "inventory.json")
    used_models = ["iPhone 13 Pro", "iPhone 14", "iPhone 15", "iPhone 16 Pro Max"]
    ready_model = "iPhone 16e"
    order_model = "iPhone 17"

    async def list_available_products():
        if not catalog_available:
            raise RuntimeError("catálogo indisponível")
        return {
            "encontrado": True,
            "seminovos": [{"nome": model} for model in [*used_models, "iPad Air"]],
            "lacrados_pronta_entrega": [{"nome": ready_model}],
            "lacrados": [{"nome": order_model}],
        }

    monkeypatch.setattr(cache, "list_available_products", list_available_products)
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "Ola"},
        {"role": "assistant", "content": "Olá! 😊 Como posso te ajudar?"},
    ]

    decision = await service.respond(
        "Gostaria de informações sobre compra de iPhone, tenho interesse em trocar o meu",
        history=history,
    )

    assert decision.reply.count(TRADE_IN_FORM) == 1
    assert decision.handoff is False
    if catalog_available:
        assert "Lista completa" in decision.reply
        for model in [*used_models, ready_model, order_model]:
            assert model in decision.reply
        assert "iPad Air" not in decision.reply
    else:
        assert "Não consegui consultar a lista de iPhones agora." in decision.reply


@pytest.mark.asyncio
async def test_iphone_sale_catalog_request_does_not_start_trade_in(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(
        object(), settings, cache_path=tmp_path / "inventory.json"
    )
    cache.items = [
        InventoryItem(
            external_id="used:iphone-15-pro-128",
            name="iPhone 15 Pro",
            category="Celular",
            capacity="128 GB",
            color="TITÂNIO AZUL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3250,
            battery_health=80,
            search_text="iphone 15 pro 128 gb titanio azul celular seminovo",
        ),
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "Boa tarde, tudo bem?"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
    ]
    text = (
        "Gostaria de conhecer um pouco mais dos modelos que vcs tem "
        "pra venda do iPhone 15"
    )

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False
    assert is_trade_in_request("Vendo iPhone 13") is True

    decision = await service.respond(text, history=history)

    assert decision.reply != TRADE_IN_FORM
    assert "lista de avaliação" not in decision.reply.lower()
    assert decision.handoff is False
    assert "iPhone 15 Pro" in decision.reply
    assert "R$ 3.250,00" in decision.reply


@pytest.mark.asyncio
async def test_downgrade_question_confirms_service_and_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Boa tarde"},
        {"role": "assistant", "content": "CWB.IPHONES agradece seu contato. Como podemos ajudar?"},
    ]

    decision = await service.respond("Vocês fazem downgrade?", history=history)

    assert is_downgrade_request("Vocês fazem downgrade?") is True
    assert decision.reply == DOWNGRADE_EVALUATION_REPLY
    assert "Fazemos downgrade sim!" in decision.reply
    assert "Qual modelo de iPhone você teria interesse em pegar?" in decision.reply
    assert "Qual modelo de iPhone você tem atualmente?" in decision.reply
    assert trade_in_em_andamento([{"role": "assistant", "content": decision.reply}])
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_downgrade_question_after_form_does_not_resend_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Vocês fazem downgrade?",
        history=[{"role": "assistant", "content": DOWNGRADE_EVALUATION_REPLY}],
    )

    assert decision.reply == DOWNGRADE_MODEL_QUESTION
    assert decision.reply != TRADE_IN_FORM
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_trade_in_negotiation_after_downgrade_form_is_handed_to_attendant(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Vamos fechar por R$ 2.000, aceito.",
        history=[{"role": "assistant", "content": DOWNGRADE_EVALUATION_REPLY}],
    )

    assert decision.handoff is True
    assert decision.reply == TRADE_IN_NEGOTIATION_REPLY


def test_downgrade_detector_ignores_software_and_non_apple_phone_requests():
    assert is_downgrade_request("Fazem downgrade do iOS?") is False
    assert is_downgrade_request("Fazem downgrade do Galaxy?") is False
    assert is_downgrade_request("Fazem downgrade do Galaxy para iPhone 13?") is False


@pytest.mark.asyncio
async def test_store_price_for_described_iphone_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "quanto paga por um iphone 17e branco 256 gigas 100% bateria 18 ciclos?",
        history=[
            {"role": "user", "content": "aoba bom dia, tudo bem?"},
            {"role": "assistant", "content": "Bom dia! Tudo bem, e com você? Como posso ajudar?"},
            {"role": "user", "content": "tudo certinho"},
            {"role": "assistant", "content": "Que bom! 😊 Como posso te ajudar?"},
        ],
    )

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False


def test_customer_price_for_described_iphone_is_not_trade_in():
    assert not is_trade_in_request(
        "quanto eu pago por um iphone 17e branco 256 gigas 100% bateria?"
    )


@pytest.mark.asyncio
async def test_bare_iphone_13_buyback_with_battery_health_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Vcs pegam o 13?? Comprei com vc.\n"
        "A bateria dele está 79%.\n"
        "Por quanto mais ou menos vcs pegam?"
    )

    decision = await service.respond(
        text,
        history=[
            {"role": "user", "content": "Oiee"},
            {
                "role": "assistant",
                "content": "CWB.IPHONES agradece seu contato. Como podemos ajudar?",
            },
        ],
    )

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_selling_iphone_with_screen_repair_and_second_iphone_sends_evaluation_form(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Tenho interesse em vender o iPhone 16 pro (preciso trocar a tela) "
        "e um iPhone 11 sem avaria"
    )

    decision = await service.respond(
        text,
        history=[
            {"role": "user", "content": "Oii"},
            {
                "role": "assistant",
                "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
            },
            {"role": "assistant", "content": "Oii! 😊 Como posso te ajudar?"},
        ],
    )

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_target_first_iphone_trade_with_cracked_back_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Olá!! Estou buscando um 17 normal ou talvez um 17 pro, "
        "tenho um 14 normal para trocar. 14 azul / 128gb / "
        "80% de bateria / Tampa traseira trincada"
    )

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_bare_iphone_13_buyback_history_keeps_condition_followup_in_evaluation(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Oiee"},
        {"role": "assistant", "content": "Oiee! Como posso te ajudar?"},
        {"role": "user", "content": "Vcs pegam o 13?? Comprei com vc"},
        {"role": "user", "content": "A bateria dele está 79%"},
        {"role": "user", "content": "Por quanto mais ou menos vcs pegam"},
        {"role": "assistant", "content": PARTS_BUYBACK_REPLY},
    ]

    decision = await service.respond(
        "Está em bom estado não tem nada quebrado",
        history=history,
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


def test_genuine_battery_buyback_stays_in_parts_flow():
    text = "Vocês compram bateria de iPhone 13?"

    assert is_parts_buyback_request(text) is True
    assert is_trade_in_request(text) is False


def test_trade_in_detector_matches_part_payment_and_avoids_unrelated_exchange():
    assert is_trade_in_request("Vocês aceitam meu iPhone como parte do pagamento?")
    assert is_trade_in_request("Posso dar meu celular de entrada?")
    assert is_trade_in_request("Quero avaliação do meu aparelho usado")
    assert not is_trade_in_request("Quero trocar a película do meu iPhone")
    assert is_trade_in_request("Vocês trocam iPhones?")
    assert is_trade_in_request("Você troca iPhone?")
    assert not is_trade_in_request("Vocês trocam a tela do iPhone?")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "Vocês fazem compras de iphones?",
        "Gostaria de saber se trocam iphones?",
        "Gostaria de encaminhar meu aparelho para avaliação",
    ],
)
async def test_generic_buyback_and_device_evaluation_request_send_form(tmp_path, text):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert is_trade_in_request("Nunca vou trocar meu iPhone 11 pelo 13") is False


def test_customer_plural_purchase_wording_is_not_a_store_buyback_question():
    assert is_trade_in_request("Quero fazer compras de iPhone na loja") is False


@pytest.mark.asyncio
async def test_generic_other_device_entry_question_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "e se aceitam outro como parte de pagamento"
    history = [
        {"role": "user", "content": "Gostaria de um 17 pro max"},
        {
            "role": "assistant",
            "content": "Temos estas opções de iPhone 17 Pro Max.",
        },
    ]

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_trade_in_request("Vocês aceitam R$ 500 como entrada?") is False


@pytest.mark.asyncio
async def test_other_device_as_part_of_value_after_catalog_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Gostaria de ver os valores dos iPhones"},
        {
            "role": "assistant",
            "content": (
                "Lista completa de iPhones disponíveis para venda, incluindo "
                "iPhone 16 seminovos por R$ 3.630 e R$ 3.850."
            ),
        },
        {"role": "user", "content": "Obrigada"},
        {"role": "assistant", "content": "Por nada! 😊"},
    ]
    text = "Vcs pegam outro como alguma parte do valor?"

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []

    cash_question = "Aceita R$ 500 como parte do valor?"
    assert is_trade_in_request(cash_question) is False
    assert is_trade_in_context_request(cash_question, history) is False


@pytest.mark.asyncio
async def test_catalog_price_difference_after_owned_iphone_profile_sends_evaluation_form(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": (
                "Olá, entro em contato para saber mais informações sobre o produto "
                "IPHONE 15 PRO MAX - TITÂNIO PRETO - 256gb de código (estoque) "
                "visto no catálogo online"
            ),
        },
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
        {
            "role": "user",
            "content": "Tenho um 14 pro max 256 funciona perfeitamente",
        },
        {
            "role": "assistant",
            "content": (
                "Sim 😊 Encontrei estas opções de IPHONE 15 PRO MAX disponíveis:\n"
                "• IPHONE 15 PRO MAX — TITÂNIO PRETO — 256GB — SEMINOVO — "
                "R$ 4.350,00 | Bat: 88%"
            ),
        },
    ]
    text = "Pede quanto de volta?"

    decision = await service.respond(text, history=history)

    assert is_trade_in_context_request(text, history) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert (
        is_trade_in_context_request(
            text,
            [
                {
                    "role": "assistant",
                    "content": (
                        "Encontrei opções de IPHONE 15 PRO MAX disponíveis por "
                        "R$ 4.350,00."
                    ),
                }
            ],
        )
        is False
    )
    assert (
        is_trade_in_context_request("Daqui quanto tempo ele volta ao estoque?", history)
        is False
    )


@pytest.mark.asyncio
async def test_resend_evaluation_form_after_generic_trade_in_question(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": "e se aceitam outro como parte de pagamento",
        },
        {
            "role": "assistant",
            "content": (
                "Sim, podemos avaliar um aparelho Apple como parte do pagamento, "
                "mas não tenho o link do formulário disponível."
            ),
        },
    ]

    decision = await service.respond(
        "me manda o formulário por favor",
        history=history,
    )

    assert is_trade_in_context_request("me manda o formulário por favor", history)
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []

    buyer_history = [
        {"role": "user", "content": "Quero ver o iPhone 15 Plus seminovo."},
        {
            "role": "assistant",
            "content": "Temos o iPhone 15 Plus seminovo disponível.",
        },
    ]
    assert not is_trade_in_context_request(
        "me manda o formulário por favor",
        buyer_history,
    )


@pytest.mark.asyncio
async def test_bare_iphone_models_shop_take_question_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Pega um 15 pro max e um 14 pro?"
    history = [
        {
            "role": "assistant",
            "content": (
                "IPHONE 16 PRO - TITÂNIO DESERTO - 256GB - SEMINOVO — "
                "R$ 4.400,00 | Bat: 87%\n"
                "IPHONE 16 PRO MAX - TITÂNIO DESERTO - 256GB - SEMINOVO — "
                "R$ 5.170,00 | Bat: 89%"
            ),
        }
    ]

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_bare_iphone_models_explicit_purchase_stays_out_of_evaluation(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Pega um 15 Pro Max e um 14 Pro pra mim? Quero comprar os dois."

    decision = await service.respond(text)

    assert is_trade_in_request(text) is False
    assert decision.reply != TRADE_IN_FORM
    assert decision.handoff is False


def test_purchase_context_keeps_owned_iphone_buyback_offer():
    assert is_trade_in_request("Vocês compram meu iPhone pra compra de um novo?")


@pytest.mark.asyncio
async def test_owned_iphone_buyback_purchase_context_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond("Vocês compram meu iPhone pra compra de um novo?")

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_shop_offer_for_detailed_iphone_profile_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Olá tudo bem? Quanto você paga em um iPhone 14, 128gb 80% bateria"

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False

    decision = await service.respond(text)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []


@pytest.mark.asyncio
async def test_complete_iphone_upgrade_with_battery_health_sends_form_on_first_turn(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Tenho um 14 pro max .80 de bateria nunca aberto, queria pegar um 17 pro max . "
        "Vcs pegam na troca?"
    )
    history = [
        {"role": "user", "content": "Bom dia"},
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
    ]

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_parts_buyback_request(text) is False


@pytest.mark.asyncio
async def test_ipad_offered_to_offset_catalog_macbook_sends_evaluation_form_with_image_context(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Na compra do macbook NEO, vocês aceitam ipad pra abater o valor?"
    history = [
        {"role": "user", "content": "Olá"},
        {
            "role": "assistant",
            "content": "Olá! 😊 Sou o Steve, da cwb.iphones. Como posso te ajudar?",
        },
        {
            "role": "assistant",
            "content": "MacBook Air 2026 M5 por R$ 9.700 e MacBook Neo 2026 por R$ 5.000.",
        },
    ]

    decision = await service.respond(
        text,
        history=history,
        image_description=(
            "Catálogo com ofertas do MacBook Air 2026 M5 e do MacBook Neo 2026, "
            "ambos produtos completos da Apple."
        ),
    )

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_explicit_buyback_question_can_identify_device_from_attached_image(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Vocês pegam esse?"

    decision = await service.respond(
        text,
        image_description="Foto de um iPad 11 A16 128 GB usado e completo.",
    )

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_non_iphone_trade_in_policy_does_not_resend_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Vocês aceitam usado como parte do pagamento?"},
        {"role": "assistant", "content": TRADE_IN_FORM},
    ]

    decision = await service.respond(
        "E se não for iPhone vcs pegam como metade do pagamento do mesmo jeito ou não?",
        history=history,
    )

    assert decision.reply == (
        "Aceitamos somente produtos da Apple como parte do pagamento, mediante avaliação. "
        "Pode ser outro produto Apple além de iPhone."
    )
    assert decision.handoff is False
    resend = await service.respond("Pode mandar a lista de avaliação de novo?", history=history)
    assert resend.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_non_apple_trade_in_text_wins_over_catalog_image_model(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Vocês pegam um Samsung na troca?"
    image_description = "Anúncio da loja com iPhone 15 Pro Max 256 GB da Apple."

    decision = await service.respond(text, image_description=image_description)

    assert is_non_apple_trade_in_request(text) is True
    assert is_non_apple_trade_in_request(f"{text} {image_description}") is True
    assert decision.reply == NON_APPLE_TRADE_IN_REPLY
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_apple_device_offer_is_kept_when_purchase_target_is_non_apple(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Na compra do Samsung, vocês aceitam meu iPad para abater o valor?"

    decision = await service.respond(text)

    assert is_non_apple_trade_in_request(text) is False
    assert is_trade_in_request(text) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_non_apple_offer_is_not_confused_with_apple_purchase_target(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Na compra do MacBook Neo, vocês aceitam meu Samsung para abater o valor?"
    )
    image_description = "Anúncio da loja: MacBook Neo 2026, produto completo da Apple."

    decision = await service.respond(text, image_description=image_description)

    assert is_non_apple_trade_in_request(text) is True
    assert decision.reply == NON_APPLE_TRADE_IN_REPLY
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_owned_non_apple_device_before_buyback_verb_stays_out_of_evaluation(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Meu Samsung, vocês aceitam para abater o valor na compra do MacBook Neo?"

    decision = await service.respond(
        text,
        image_description="Anúncio da loja: MacBook Neo 2026, produto completo da Apple.",
    )

    assert is_non_apple_trade_in_request(text) is True
    assert decision.reply == NON_APPLE_TRADE_IN_REPLY
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_non_apple_acceptance_question_precedes_catalog_interest_image_route(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Me interessei nesse Galaxy, vocês aceitam?"
    image_description = "Anúncio da loja: iPhone 15 Pro Max 256 GB da Apple."

    decision = await service.respond(text, image_description=image_description)

    assert is_non_apple_trade_in_request(text) is True
    assert decision.reply == NON_APPLE_TRADE_IN_REPLY
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_non_apple_loose_part_request_keeps_parts_reply_with_catalog_image(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Vocês compram bateria de Samsung?"

    decision = await service.respond(
        text,
        image_description="Anúncio da loja: iPhone 15 Pro Max 256 GB da Apple.",
    )

    assert is_parts_buyback_request(text) is True
    assert decision.reply == PARTS_BUYBACK_REPLY
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_catalog_purchase_interest_with_image_does_not_start_trade_in(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Me interessei nesse MacBook Neo, quero comprar."
    image_description = "Anúncio da loja: MacBook Neo 2026, produto completo da Apple."

    decision = await service.respond(text, image_description=image_description)

    assert is_trade_in_request(text) is False
    assert decision.reply != TRADE_IN_FORM
    assert decision.handoff_reason != "Avaliação de aparelho usado para parte do pagamento"


@pytest.mark.asyncio
async def test_iphone_buyback_with_battery_percentage_after_battery_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "assistant",
            "content": (
                "Sim 😊 Encontrei estas opções de iPhone 17 Pro disponíveis: "
                "512 GB NOVO LACRADO por R$ 8.700,00 e 256 GB NOVO LACRADO "
                "por R$ 7.300,00."
            ),
        }
    ]
    text = (
        "Outra coisa vocês pegam um iPhone 16 rosa, original com garantia "
        "da Apple bateria 98%"
    )

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False


@pytest.mark.asyncio
async def test_buyback_price_with_quantos_after_greeting_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Os\nOlá bom dia"},
        {"role": "assistant", "content": "Olá, bom dia! 😊 Como podemos ajudar?"},
    ]
    text = "Gostaria de verificar quantos vcs pagam no iPhone 16 rose, bateria 90% nunca trocado nada"

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_buyback_price_with_battery_percent_da_bateria_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "oi quanto vcs pagam no iphone 16 rosa 92% da bateria 128"

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_pegaria_detailed_iphone_offer_sends_evaluation_form_with_catalog_history(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "E por quanto vc pegaria um iPhone 14 Plus 128 com 80% de bateria e "
        "a tela do fundo quebrada, tudo funcionando perfeitamente?"
    )
    history = [
        {
            "role": "assistant",
            "content": "Temos o iPhone 17 Pro Max 256GB por R$ 8.500,00.",
        }
    ]

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert is_trade_in_request(text) is True


@pytest.mark.asyncio
async def test_pegem_detailed_iphone_offer_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Pegem por quanto iPhone 11 128gb\n"
        "Nenhuma peça nunca trocada\n"
        "Bateria original 72%\n"
        "Ainda tenho a caixinha também\n"
        "Sem risco e sem quebrados?"
    )

    decision = await service.respond(text)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert is_trade_in_request(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "Quanto custa um iPhone 14, 128GB, com 80% de bateria?",
        "Quanto custa trocar a bateria do meu iPhone 14?",
    ],
)
def test_catalog_and_repair_questions_are_not_shop_device_offers(text):
    assert is_trade_in_request(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "Tenho iPhone 13\nE Samsung S25FE\nPegaria eles na jogada, pelo lacrado?",
        "tem Iphone 15? se sim, pegaria na jogada outros telefones?\nTenho iPhone 13",
    ],
)
@pytest.mark.asyncio
async def test_jogada_device_offer_sends_evaluation_form(tmp_path, text):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


def test_bare_model_trade_in_guard_does_not_capture_non_apple_device():
    assert is_trade_in_request("Xiaomi 13 Pro para troca, 90% bateria, com caixa") is False


def test_parts_buyback_detector_does_not_capture_customer_purchase_of_a_part():
    assert is_parts_buyback_request("Quero comprar uma tela para meu iPhone") is False


@pytest.mark.parametrize(
    "text",
    [
        "Vocês compram peças de iPhone?",
        "Vocês compram peças de iPhones?",
        "A loja compra tela de iPhone?",
        "A loja compra a bateria do telefone antigo?",
    ],
)
def test_parts_buyback_detector_keeps_part_as_the_buyback_target(text):
    assert is_parts_buyback_request(text) is True


def test_battery_named_as_the_return_item_stays_a_parts_buyback_request():
    text = "Vocês aceitam a bateria do meu iPhone na volta? Ela está com 81% de saúde."

    assert is_parts_buyback_request(text) is True
    assert is_trade_in_request(text) is False


def test_parts_buyback_detector_ignores_part_details_in_upgrade_request():
    text = (
        "Olá, tudo bem? 😊 Gostaria de consultar a possibilidade de fazer um upgrade para o "
        "iPhone 17 Pro Max, 256 GB, na cor laranja-cósmico. Tenho um iPhone 16 Pro Max, "
        "256 GB, branco, em estado impecável, sou a única dona. O aparelho está com 90% "
        "de saúde da bateria e possui película na parte frontal, traseira e nas lentes das "
        "câmeras. Gostaria de saber quanto vocês avaliam o meu aparelho na troca e qual seria "
        "a diferença a pagar no upgrade. Obrigada! 😊"
    )

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False


@pytest.mark.asyncio
async def test_owned_iphone_battery_replacement_context_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Luan tenho o meu celular iPhone 14 de 256gb e gostaria de saber se você compra, "
        "a bateria tem que trocar pq usei muuuuito pra trabalhar e sabe como é, acho que tá em 82% só. "
        "Mas dependendo do valor que tu me pagar vale a pena trocar pra vender"
    )

    decision = await service.respond(text)

    assert is_parts_buyback_request(text) is False
    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert "assistência técnica" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_owned_iphone_offered_for_business_with_connector_defect_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Tenho um 13 pro Max 128 azul sierra pra negócio. Ele está com defeito no "
        "conector de carga. Não mandamos arrumar, estamos usando um powerbank. "
        "Pega no negócio?"
    )

    decision = await service.respond(
        text,
        image_description="Descrição visual da imagem recebida: fotos de um iPhone 13 Pro Max azul Sierra.",
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []
    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False


@pytest.mark.asyncio
async def test_connector_defect_question_without_device_offer_does_not_send_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Meu iPhone 13 Pro Max está com defeito no conector de carga. Vocês consertam?"

    decision = await service.respond(text)

    assert is_trade_in_request(text) is False
    assert decision.handoff is True
    assert decision.reply != TRADE_IN_FORM
    assert "atendente" in decision.reply.lower()


def test_parts_buyback_detector_ignores_complete_device_details_after_buyback_question():
    text = (
        "Queria saber se vcs pegam iPhone 17\n"
        "17 com caixa 2 meses de uso\n"
        "256gb 100% bateria\n"
        "Impecável\n"
        "Quanto vcs pagam?"
    )

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False


def test_credit_limit_is_not_a_device_sale_offer():
    assert is_trade_in_request("To vendo meu limite") is False


def test_catalog_price_recall_is_not_a_device_sale_offer():
    text = "Minha irmã estava vendo um celular contigo, não lembro o número, era 1200"

    assert is_trade_in_request(text) is False


@pytest.mark.asyncio
async def test_catalog_price_recall_from_vcs_followed_by_interest_stays_in_catalog_flow(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": "Fala Mãe, é o Caio, estou com o número da minha mãe aqui",
        },
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
    ]
    text = (
        "Eu tava vendo o iPhone 13 de vcs lá q tá por 1210\n"
        "Eu estou bem interessado nele"
    )

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False
    assert decision.reply != TRADE_IN_FORM
    assert decision.handoff is False


def test_new_phone_payment_split_is_not_trade_in():
    text = (
        "Tenho interesse no iPhone 17 Pro Max. Fazer uma parte do pagamento "
        "a vista e parcelar o restante no cartao."
    )
    history = [
        {"role": "user", "content": "Quanto esta o iPhone 17 Pro Max?"},
        {"role": "assistant", "content": "iPhone 17 Pro Max 256 GB: R$ 7.800"},
    ]

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False


@pytest.mark.asyncio
async def test_literal_semi_purchase_does_not_open_trade_in_form(tmp_path):
    settings = Settings(
        openai_api_key=None,
        google_sheets_enabled=False,
        faq_path=str(tmp_path / "faq.yaml"),
    )
    cache = StoreCatalogCache(
        object(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="used:iphone-15-semi",
            name="iPhone 15",
            category="Celular",
            capacity="128 GB",
            color="PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2830,
            battery_health=90,
            search_text="iphone 15 128 gb preto celular seminovo",
        )
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    text = "O Vinicius me indicou vocês pra compra de um iPhone semi"
    history = [
        {"role": "user", "content": "Olá boa tarde"},
        {"role": "assistant", "content": "Olá, boa tarde! 😊 Como posso ajudar?"},
    ]

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.product_references == ["used:iphone-15-semi"]
    assert "lista de avaliação" not in decision.reply.lower()
    assert "iPhone 15" in decision.reply
    assert "SEMINOVO" in decision.reply


@pytest.mark.asyncio
async def test_voice_catalog_purchase_observation_does_not_open_trade_in_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-13-branco-128",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            color="BRANCO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=1740,
            source="mercado_phone",
            search_text="iphone 13 branco 128gb celular seminovo",
        )
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    text = (
        "Oi, boa tarde. Então, eu gostei do iPhone, sim, o iPhone 13, mas eu não vou poder "
        "comprar ele agora, esse mês, só pra mês que vem, que daí eu vou presentear ele pra "
        "minha irmã. Mas daí, se por acaso, né, até lá vender esse iPhone 13 e eu ver que, né, "
        "teve um 12 Pro disponível ainda, ou, né, se repor outro 13, eu compro. Mas eu tava "
        "dando uma olhadinha só."
    )
    history = [
        {"role": "user", "content": "Boa tarde! o Iphone 13 - Branco de 1740 ainda está disponível ?"},
        {
            "role": "assistant",
            "content": "Sim, o iPhone 13 Branco por R$ 1.740,00 ainda está disponível.",
        },
    ]

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.product_references == ["iphone-13-branco-128"]
    assert "lista de avaliação" not in decision.reply.lower()
    assert "iPhone 13" in decision.reply
    assert "R$ 1.740,00" in decision.reply


@pytest.mark.asyncio
async def test_story_interest_in_iphone_16_pro_max_uses_catalog_not_trade_in_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(
        openai_api_key=None,
        google_sheets_enabled=False,
        faq_path=str(tmp_path / "faq.yaml"),
    )
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-16-pro-max-256",
            name="iPhone 16 Pro Max",
            category="Celular",
            capacity="256 GB",
            color="TITÂNIO PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=5200,
            battery_health=100,
            search_text="iphone 16 pro max 256 gb titanio preto celular seminovo",
        )
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    text = "estava vendo o story, me interessei no iphone 16 pro max 256gb"
    history = [
        {"role": "user", "content": "boa tarde, tudo bem?"},
        {
            "role": "assistant",
            "content": "Boa tarde! Tudo bem, e com você? Como posso ajudar? 😊",
        },
        {"role": "user", "content": "estou bem também"},
        {"role": "assistant", "content": "Que bom! 😊 Como posso ajudar você hoje?"},
    ]

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False
    assert decision.handoff is False
    assert decision.product_references == ["iphone-16-pro-max-256"]
    assert "lista de avaliação" not in decision.reply.lower()
    assert "iPhone 16 Pro Max" in decision.reply
    assert "256 GB" in decision.reply
    assert "R$ 5.200,00" in decision.reply


@pytest.mark.asyncio
async def test_possibility_to_buy_iphone_16_pro_max_returns_catalog_options(tmp_path):
    settings = Settings(
        openai_api_key=None,
        google_sheets_enabled=False,
        faq_path=str(tmp_path / "faq.yaml"),
    )
    cache = StoreCatalogCache(
        object(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="used:iphone-16-pro-max-256",
            name="iPhone 16 Pro Max",
            category="Celular",
            capacity="256 GB",
            color="TITÂNIO PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=5200,
            battery_health=100,
            search_text="iphone 16 pro max 256 gb titanio preto celular seminovo",
        ),
        InventoryItem(
            external_id="used:iphone-16-pro-max-512",
            name="iPhone 16 Pro Max",
            category="Celular",
            capacity="512 GB",
            color="TITÂNIO NATURAL",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=5750,
            battery_health=100,
            search_text="iphone 16 pro max 512 gb titanio natural celular seminovo",
        ),
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    text = "Estou vendo na possibilidade de comprar um iPhone 16 Pro Max"
    history = [
        {"role": "user", "content": "Boa noite!"},
        {"role": "assistant", "content": "Como podemos ajudar?"},
    ]

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert set(decision.product_references) == {
        "used:iphone-16-pro-max-256",
        "used:iphone-16-pro-max-512",
    }
    assert "lista de avaliação" not in decision.reply.lower()
    assert "iPhone 16 Pro Max" in decision.reply
    assert "256 GB" in decision.reply
    assert "512 GB" in decision.reply


@pytest.mark.parametrize(
    "text",
    [
        "quero comprar um iphone",
        "quero comprar um iphone usado",
        "quero comprar iphones usados",
        "tem iphone usado?",
        "tem usado?",
        "vou dar 2000 de entrada",
        "a entrada vai ser em dinheiro e o restante no pix",
        "voces aceitam cartao?",
        "voces compram da Apple?",
        "voces compram Samsung?",
        "nao quero trocar, so comprar",
        "meu celular foi roubado, preciso comprar um novo",
        "buscar na loja",
    ],
)
def test_trade_in_guard_does_not_capture_purchase_stock_or_payment(text):
    assert is_trade_in_request(text) is False


@pytest.mark.asyncio
async def test_non_apple_exchange_question_returns_policy_reply_without_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond("Gostaria de saber se você pega Samsung na troca?")

    assert decision.handoff is False
    assert "somente produtos da apple" in decision.reply.lower()
    assert "lista de avaliação" not in decision.reply.lower()


@pytest.mark.parametrize(
    "text",
    [
        "voces compram algum produto Apple?",
        "a loja compra celular usado?",
        "vc pegaria ele ainda como forma de pagamento?",
        "da pra usar ele de entrada?",
        "quero comprar um 15 novo e dar meu celular como entrada",
        "quero vender meu iphone 13",
        "vendo meu iphone 11 pro max",
        "tenho um iPhone 11 Pro Max para vender",
        "estou vendendo meu iPhone 11 Pro Max",
    ],
)
def test_trade_in_guard_keeps_buyback_and_device_entry_requests(text):
    assert is_trade_in_request(text) is True


@pytest.mark.asyncio
async def test_malformed_store_buyback_question_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Vocês comprar iPhone usados aí ?"
    history = [
        {"role": "user", "content": "Bom dia"},
        {
            "role": "assistant",
            "content": (
                "Cwb.iphones agradece seu contato. Como podemos ajudar?\n\n"
                "Estamos em recesso até o dia 09/09, retornamos ao normal dia 10/09. "
                "Agradecemos a compreensão."
            ),
        },
    ]

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "Gostaria de saber se vocês compram iphones tbm",
        "Gostaria de saber se vocês compram iphones tbm\n??",
    ],
)
async def test_plural_iphone_buyback_question_sends_evaluation_form(tmp_path, text):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Boa tarde"},
        {"role": "assistant", "content": "Boa tarde! 😊 Como posso te ajudar?"},
    ]

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_owned_ipad_11_sale_with_pronoun_sends_evaluation_list(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Tenho um Ipad 11 A16 com 3/4 meses de uso. Gostaria de vendê-lo, "
        "ainda está na garantia. Mas usei muito pouco e não me fez útil. "
        "Sem detalhes."
    )
    history = [
        {"role": "user", "content": "Boa tarde"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
        {"role": "assistant", "content": "Boa tarde! 😊 Como posso te ajudar?"},
    ]

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_negated_pronominal_ipad_sale_does_not_start_evaluation(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Tenho um iPad, mas não gostaria de vendê-lo."

    decision = await service.respond(text)

    assert is_trade_in_request(text) is False
    assert decision.reply != TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


def test_trade_in_history_marker_only_counts_assistant_form():
    assert trade_in_em_andamento(
        [{"role": "assistant", "content": TRADE_IN_FORM}]
    ) is True
    assert trade_in_em_andamento(
        [{"role": "user", "content": TRADE_IN_FORM}]
    ) is False
    assert is_trade_in_negotiation("vamos fechar R$ 400") is True
    assert is_trade_in_negotiation("buscar na loja") is False


def test_completed_trade_in_form_requires_non_empty_answers():
    assert is_completed_trade_in_form(TRADE_IN_FORM) is False
    assert is_completed_trade_in_form(
        "Marcas de uso?\nR: nao\n"
        "Riscos na tela?\nR: nao\n"
        "Tem algo quebrado/defeituoso?\nR: nao\n"
        "Qual a % da Saúde da bateria?\nR: 71%"
    ) is True


@pytest.mark.asyncio
async def test_trade_in_negotiation_after_form_is_handed_off_without_price(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "vamos fechar R$ 400",
        history=[{"role": "assistant", "content": TRADE_IN_FORM}],
    )

    assert decision.handoff is True
    assert decision.reply == TRADE_IN_NEGOTIATION_REPLY
    assert "400" not in decision.reply


@pytest.mark.asyncio
async def test_filled_evaluation_form_after_bot_form_is_forwarded_to_attendant(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    filled_form = (
        "Qual modelo de iPhone?\n"
        "R: iPhone 13\n"
        "Gb: 128\n"
        "Cor: azul\n"
        "Se não for iPhone, informe qual produto Apple:\n"
        "R:\n"
        "Comprou ele novo ou semi novo?\n"
        "R: seminovo\n"
        "Acessórios que acompanham?\n"
        "R: carregador e capinha\n"
        "Marcas de uso?\n"
        "R: algumas\n"
        "Riscos na tela?\n"
        "R: um apenas\n"
        "Tem algo quebrado/defeituoso?\n"
        "(Mesmo que simples informar qualquer anormalidade)\n"
        "R: não\n"
        "Possui algo que já foi trocado ou feito algum reparo?\n"
        "R: não\n"
        "É desbloqueado chip todas operadoras?\n"
        "R: sim\n"
        "Qual a % da Saúde da bateria? (Veja em Ajustes > Bateria > Saúde da bateria)\n"
        "R: 71%\n"
        "Valor que pretende no seu usado? (Lembrando que precisamos de margem para revenda)\n"
        "R: 1.500, mas pode analisar melhor\n"
        "Ainda tem garantia Apple? Se sim, quanto?\n"
        "R: não\n"
        "Se puder mandar fotos agradecemos.\n"
        "Com essas informações já podemos fazer uma avaliação prévia!!\n"
        "Só avaliamos produtos da marca Apple. Após preencher, vou encaminhar o atendimento para um atendente concluir a avaliação."
    )

    history = [
        {"role": "user", "content": "Bom dia, vocês só trabalham com seminovos?"},
        {
            "role": "assistant",
            "content": "Também trabalhamos com lacrados por encomenda e temos seminovos em estoque.",
        },
        {"role": "user", "content": "Eu tenho o 13 e queria mudar pro 16 ou 17."},
        {
            "role": "assistant",
            "content": "Temos iPhone 16 e 17 disponíveis. Você pretende usar seu iPhone 13 como parte do pagamento?",
        },
        {
            "role": "user",
            "content": "Isso, usaria o 13 como parte e o restante à vista.",
        },
        {"role": "assistant", "content": TRADE_IN_FORM},
    ]

    decision = await service.respond(filled_form, history=history)

    assert decision.handoff is True
    assert decision.reply == TRADE_IN_NEGOTIATION_REPLY
    assert "assistência técnica" not in decision.reply.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("followup", ["", "\nQuero fazer upgrade"])
async def test_upgrade_profile_without_asking_price_is_forwarded(tmp_path, followup):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    request = "Tenho um iPhone 17 que comprei em setembro e queria trocar por um 17 Pro ou 18 Pro."
    initial_decision = await service.respond(request)
    assert not initial_decision.handoff
    assert TRADE_IN_FORM in initial_decision.reply
    history = [
        {"role": "user", "content": request},
        {"role": "assistant", "content": initial_decision.reply},
    ]
    profile = (
        "iPhone 17 256 GB\n"
        "Salvia\n"
        "100% bateria\n"
        "Sem marcas de uso\n"
        "Perfeito estado\n"
        "Sem manutenção\n"
        "Cabo e caixa\n\n"
        "Comprei novo em setembro então tá na garantia ainda"
        + followup
    )

    decision = await service.respond(profile, history=history)

    assert decision.handoff is True
    assert decision.handoff_reason == TRADE_IN_REASON
    assert decision.reply == TRADE_IN_NEGOTIATION_REPLY
    assert not is_unlabeled_trade_in_form_response(profile, history[:1])
    assert not is_unlabeled_trade_in_form_response("iPhone 17 256 GB\n100% bateria", history)


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["", "Quero trocar esse meu no 15 pro Max\n"])
async def test_trade_in_profile_without_storage_unit_continues_evaluation(tmp_path, prefix):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    request = "Gostaria de saber se pega na troca um 15 pro 128 impecável"
    initial = await service.respond(f"{request}\nSem marca de uso branco\n89% bateria")
    assert initial.reply == TRADE_IN_FORM
    history = [
        {"role": "user", "content": "Vc tem 15 pro Max 256"},
        {"role": "assistant", "content": "Temos iPhone 15 Pro Max 256GB seminovo."},
        {"role": "user", "content": request},
        {"role": "assistant", "content": initial.reply},
    ]
    profile = (
        "iPhone 15 pro 128\nBranco\nNunca foi aberto\nSem marca de usos\n"
        "Novo\nSem riscos na tela\nDesbloqueado todas opearadoras\n"
        "89% bateria\nImpecável sem detalhes"
    )

    decision = await service.respond(prefix + profile, history=history)

    assert decision.reply == TRADE_IN_NEGOTIATION_REPLY
    assert decision.handoff
    assert decision.handoff_reason == TRADE_IN_REASON
    assert not decision.product_references
    assert not is_unlabeled_trade_in_form_response("Vocês têm iPhone 15 Pro 128 novo?", history)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "followup",
    [
        "",
        "\nQuando ficaria o semi novo com o meu na troca",
        "\nQuanto ficaria o seminovo com o meu na troca?",
    ],
)
async def test_trade_in_profile_with_color_and_separate_capacity_after_catalog(tmp_path, followup):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Queria tocar meu celular"},
        {"role": "user", "content": "Tenho um 13 e queria o 16 ou 17"},
        {"role": "assistant", "content": TRADE_IN_FORM},
        {"role": "assistant", "content": "Temos iPhone 17 seminovo de 256 GB por R$ 5.650."},
    ]
    profile = (
        "iPhone 13 na cor rosa\n128gb\nComprei semi novo em janeiro desse ano\n"
        "Sem marcas de uso ou riscos na tela e também sem defeitos\n"
        "Nunca fiz nenhum reparo e nem troquei peça\nChip desbloqueado\n78% de bateria"
    )

    decision = await service.respond(profile + followup, history=history)

    assert decision.reply == TRADE_IN_NEGOTIATION_REPLY
    assert decision.handoff
    assert decision.handoff_reason == TRADE_IN_REASON
    assert not decision.product_references
    assert not is_unlabeled_trade_in_form_response(
        "iPhone 16 na cor rosa\n128gb\nVocês têm seminovo sem riscos, desbloqueado, com 90% de bateria?",
        history,
    )


@pytest.mark.asyncio
async def test_ordered_buyback_answers_with_grouped_price_are_forwarded(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    request = "Por quantos vcs pegam um iPhone 15 pro Max bateria 84%"
    initial_decision = await service.respond(request)
    assert initial_decision.reply == TRADE_IN_FORM
    assert not initial_decision.handoff
    history = [
        {"role": "user", "content": request},
        {"role": "assistant", "content": initial_decision.reply},
    ]
    filled_form = (
        "iPhone 15 pro Max\n258\nNatural\nSemi-novo\nCapinhas (9capinhas)\n"
        "Não\nNão\nNão\nTela\nSim\n84%\n3,400\nNão sei"
    )

    decision = await service.respond(filled_form, history=history)

    assert decision.reply == TRADE_IN_NEGOTIATION_REPLY
    assert decision.handoff is True
    assert decision.handoff_reason == TRADE_IN_REASON
    assert not decision.product_references


@pytest.mark.asyncio
async def test_ordered_trade_in_answers_with_inline_color_and_capacity(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Olá, tudo bem ?"},
        {"role": "assistant", "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?"},
    ]
    request = "Vcs aceitam o usado na troca?"
    initial = await service.respond(request, history=history)
    assert initial.reply == TRADE_IN_FORM
    assert not initial.handoff
    history.extend([
        {"role": "user", "content": request},
        {"role": "assistant", "content": initial.reply},
    ])
    answers = "14 Pro, Preto, 256GB\nSemi novo \nCarregador \nSim\nNão\nNão\nNão \nSim\n90%\n2.400\nNão."

    decision = await service.respond(answers, history=history)

    assert decision.reply == TRADE_IN_NEGOTIATION_REPLY
    assert decision.handoff is True
    assert decision.handoff_reason == TRADE_IN_REASON
    assert not decision.product_references
    assert not is_unlabeled_trade_in_form_response(answers, history[:2])
    assert not is_unlabeled_trade_in_form_response(
        "14 Pro, Preto, 256GB\nSemi novo\nCarregador\n90%\n2.400", history
    )

    purchase = await service.respond(
        "Vocês têm iPhone 14 Pro preto de 256GB em estoque?", history=history
    )
    assert "estoque" in purchase.reply
    assert not purchase.handoff


@pytest.mark.asyncio
async def test_unlabeled_evaluation_answers_with_past_repair_are_forwarded_to_attendant(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Vocês compram iPhone?"},
        {"role": "assistant", "content": TRADE_IN_FORM},
    ]
    filled_form = (
        "15 pro Max\n"
        "Novo\n"
        "Somente a caixa\n"
        "Sem marcas de uso\n"
        "Sem risco na tela\n"
        "Nada quebrado\n"
        "Foi trocado a tela e bateria na autorizada Apple com Nave\n"
        "Desbloqueado\n"
        "Bateria 100%\n"
        "2700\n"
        "Sem garantia"
    )

    assert is_completed_trade_in_form(filled_form) is False
    assert is_unlabeled_trade_in_form_response(filled_form, history) is True
    decision = await service.respond(
        filled_form,
        history=history,
        image_description="Fotos do iPhone 15 Pro Max recebido junto com as respostas.",
    )

    assert decision.handoff is True
    assert decision.handoff_reason == TRADE_IN_REASON
    assert decision.reply == TRADE_IN_NEGOTIATION_REPLY
    assert "assistência técnica" not in decision.reply.lower()

    explicit_repair = f"{filled_form}\nQuero consertar meu iPhone."
    assert is_unlabeled_trade_in_form_response(explicit_repair, history) is False
    repair_decision = await service.respond(explicit_repair, history=history)

    assert repair_decision.handoff is True
    assert repair_decision.reply == TECHNICAL_ASSISTANCE_REPLY


@pytest.mark.asyncio
async def test_repair_after_evaluation_form_remains_technical_assistance(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Quero trocar a bateria do meu iPhone.",
        history=[{"role": "assistant", "content": TRADE_IN_FORM}],
    )

    assert decision.handoff is True
    assert "assistência técnica" in decision.reply.lower()


@pytest.mark.asyncio
async def test_trade_in_response_is_form_and_handoff(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond("Vocês pegam meu iPhone como parte do pagamento?")

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert "Qual modelo de iPhone?" in decision.reply
    assert "Saúde da bateria" in decision.reply


@pytest.mark.asyncio
async def test_plural_used_phone_buyback_after_catalog_reply_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Vocês compram celulares usados?"

    decision = await service.respond(
        text,
        history=[
            {"role": "user", "content": "Gostaria de saber o valor do iPhone 17 roxo 256gb"},
            {
                "role": "assistant",
                "content": (
                    "Sim 😊 Encontrei estas opções de iPhone 17 disponíveis: "
                    "iPhone 17 Lavanda 256 GB NOVO LACRADO por R$ 5.600,00."
                ),
            },
        ],
    )

    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_owned_iphone_entry_difference_after_catalog_reply_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Dando o meu 13 pro max de 128gb dourado, bateria 78%, sem marcas de uso, "
        "sem peças trocadas. Quanto eu teria que dar na volta?"
    )
    history = [
        {
            "role": "user",
            "content": "Boa noite, você tem o iPhone 16 Plus rosa de 256gb disponível?",
        },
        {
            "role": "assistant",
            "content": "16 plus 256gb rosa seminovo: 4.100,00\nO que acha?",
        },
    ]

    decision = await service.respond(text, history=history)

    assert is_parts_buyback_request(text) is False
    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_store_purchased_iphone_trade_difference_after_catalog_offer_sends_evaluation_form(
    tmp_path,
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Eu peguei com vcs o 13 pro Max 1 TB / saúde bateria em 83% - "
        "Qual seria a diferença no 15 pro Max 256 ??"
    )
    history = [
        {"role": "user", "content": "Usado não tem nada ?"},
        {
            "role": "assistant",
            "content": (
                "De 512 GB, não encontrei nenhum iPhone seminovo disponível. "
                "Tenho estas opções seminovas em outras capacidades:\n"
                "• iPhone 15 Pro Max — 256 GB, titânio preto, bateria 88% — R$ 4.350\n"
                "• iPhone 15 Pro — 128 GB, titânio azul, bateria 80% — R$ 3.250\n"
                "• iPhone 15 — 128 GB, rosa, bateria 80% — R$ 2.420"
            ),
        },
    ]

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is True

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []


def test_store_purchased_iphone_stock_followup_after_catalog_offer_stays_out_of_evaluation():
    text = (
        "Eu peguei com vcs o 13 pro Max 1 TB / saúde bateria em 83% - "
        "o 15 pro Max 256 está disponível?"
    )
    history = [
        {"role": "user", "content": "Usado não tem nada ?"},
        {
            "role": "assistant",
            "content": (
                "Tenho estas opções seminovas disponíveis: "
                "iPhone 15 Pro Max — 256 GB, titânio preto, bateria 88% — R$ 4.350"
            ),
        },
    ]

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False


@pytest.mark.asyncio
async def test_progressive_used_iphone_buyback_question_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Qual é a média que vcs estão pegando os iPhones 15 pro usados?"

    decision = await service.respond(text)

    assert is_parts_buyback_request(text) is False
    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


def test_progressive_parts_buyback_question_stays_out_of_evaluation_form():
    text = "Vocês estão pegando bateria usada?"

    assert is_parts_buyback_request(text) is True
    assert is_trade_in_request(text) is False


@pytest.mark.asyncio
async def test_iphone_16_pro_max_offer_na_volta_with_battery_health_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Olá boa noite tudo bem? Vcs teriam o 16 pro Max 512gb? E aceitam o meu na volta? "
        "Ele está com 81% de bateria atualmente"
    )

    decision = await service.respond(text)

    assert is_parts_buyback_request(text) is False
    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_abbreviated_pegm_trade_in_question_returns_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Oii qual valor vcs pegM na troca, iPhone 13 pro max, 128gb 83% bateria?"
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_detailed_bare_iphone_trade_up_question_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Boa tarde"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
    ]
    text = (
        "Por quanto vocês pegam 14 pro Max roxo, 83% a bateria e 128gb? "
        "Quero trocar pelo 16 pro Max"
    )

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False


@pytest.mark.asyncio
async def test_abbreviated_exchange_model_with_condition_details_returns_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Olá!\n"
        "17 pro max, qual valor e condições de pagamento?\n"
        "13 Pro max para troca. Comprado novo. Sem manutenção, nunca aberto, "
        "sem defeitos, 128gb, 78% Saúde bateria, com caixa, grafite.",
        image_description="Descrição visual da imagem recebida: iPhone 13 Pro Max seminovo",
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_batched_exchange_battery_detail_returns_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "iPhone 14\n128 Hb\nNa troca\nBonito\n78 de bateria",
        history=[
            {
                "role": "assistant",
                "content": "Valores para pagamento no cartão de crédito pela máquina física.",
            }
        ],
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_multiple_iphone_exchange_offer_with_battery_details_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Então queria trocar um iphone 14 85% de bateria 128 gb e um 16 pro max "
        "93% bateria e 256 gb por um 17 pro, pode ser usado também não precisa ser novo lacrado"
    )

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_counted_plural_iphone_trade_in_question_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Estou com 3 iPhones e gostaria de saber se vocês pegam na troca"
    history = [
        {"role": "user", "content": "Boa tarde"},
        {
            "role": "assistant",
            "content": "CWB.IPHONES agradece seu contato. Como podemos ajudar?",
        },
    ]

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is True
    assert is_trade_in_context_request(text, history) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False

    buyer_text = "Quero comprar 3 iPhones. Vocês aceitam cartão?"
    buyer_decision = await service.respond(buyer_text, history=history)

    assert is_trade_in_request(buyer_text) is False
    assert "lista de avaliação" not in buyer_decision.reply.lower()
    assert buyer_decision.handoff is False


@pytest.mark.asyncio
async def test_compact_exchange_offer_with_bare_model_and_battery_returns_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Boa tarde, vc aceita na troca um 17 256, 93% de bateria"

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_batched_buyback_price_and_upgrade_request_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Gostaria de verificar o preço que vcs pagam em um\n"
        "iPhone 12\n"
        "Cor branca\n"
        "64 gb\n"
        "76% de bateria\n"
        "Queria trocar por iPhone 13 com 128gb"
    )

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False

    decision = await service.respond(text)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert "assistência técnica" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_implicit_owned_iphone_upgrade_offer_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    text = (
        "Olá tudo bem tenho um 12 normal preto 128gb todo original só a bateria trocada "
        "tela original fece id funciona perfeitamente, queria o 15 pró ou o 16 pró ou o 17 pró "
        "teria essas opções pra dia 08"
    )
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False

    decision = await service.respond(text)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_catalog_upgrade_of_owned_iphone_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Esse teria?"},
        {
            "role": "assistant",
            "content": (
                "Sim! Os três modelos da imagem aparecem disponíveis no catálogo, "
                "todos seminovos e pretos: iPhone 16 128 GB (bateria 90%), "
                "iPhone 16 256 GB (88%) e iPhone 16 Plus 128 GB (100%)."
            ),
        },
    ]
    text = "Como seria pra fazer um upgrade? Eu tenho o 13 pro Max"

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is True

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []


@pytest.mark.parametrize(
    ("history", "text"),
    [
        (
            [
                {"role": "user", "content": "Os 15 que vc tem é valor"},
                {
                    "role": "assistant",
                    "content": (
                        "Tenho estas opções de iPhone 15: seminovo, 256 GB, verde, "
                        "bateria com 87%: R$ 2.890, disponível para venda; novo "
                        "lacrado, 128 GB: R$ 4.400, por encomenda."
                    ),
                },
                {"role": "user", "content": "Eu tenho um 13 aceita na troca"},
            ],
            "Como parte de apagamento",
        ),
        (
            [
                {"role": "user", "content": "Os 15 que vc tem é valor"},
                {
                    "role": "assistant",
                    "content": (
                        "Tenho estas opções de iPhone 15: seminovo, 256 GB, verde, "
                        "bateria com 87%: R$ 2.890, disponível para venda; novo "
                        "lacrado, 128 GB: R$ 4.400, por encomenda."
                    ),
                },
            ],
            "Eu tenho um 13 aceita na troca. Como parte de apagamento",
        ),
    ],
)
@pytest.mark.asyncio
async def test_bare_iphone_trade_offer_after_catalog_sends_evaluation_form(
    history, text, tmp_path
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    assert is_trade_in_context_request(text, history) is True

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []


@pytest.mark.asyncio
async def test_bare_iphone_buyback_price_after_newer_catalog_request_sends_evaluation_form(
    tmp_path,
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Qual valor do 18 pro Max"},
        {
            "role": "assistant",
            "content": (
                "Encontrei estas opções de iPhone 18 Pro Max disponíveis: "
                "512 GB por R$ 12.200,00, 256 GB por R$ 11.100,00 e "
                "1 TB por R$ 15.200,00."
            ),
        },
    ]
    text = "Pega 17 pro Max por quantos"

    assert is_trade_in_context_request(text, history) is True

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_newer_catalog_context_does_not_turn_a_direct_price_question_into_trade_in(
    tmp_path,
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Qual valor do 18 pro Max"},
        {
            "role": "assistant",
            "content": (
                "Encontrei estas opções de iPhone 18 Pro Max disponíveis: "
                "512 GB por R$ 12.200,00, 256 GB por R$ 11.100,00 e "
                "1 TB por R$ 15.200,00."
            ),
        },
    ]
    text = "Qual o valor do iPhone 17 Pro Max de 256 GB?"

    assert is_trade_in_context_request(text, history) is False

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply != TRADE_IN_FORM


@pytest.mark.asyncio
async def test_unrelated_ios_question_does_not_reuse_old_bare_iphone_trade_offer(
    tmp_path,
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "assistant",
            "content": "Encontrei iPhone 15 disponível no catálogo por R$ 2.890.",
        },
        {"role": "user", "content": "Eu tenho um 13 aceita na troca"},
    ]
    text = "Como faço upgrade do iOS no iPhone 13?"

    assert is_trade_in_context_request(text, history) is False

    decision = await service.respond(text, history=history)

    assert decision.reply != TRADE_IN_FORM


@pytest.mark.asyncio
async def test_iphone_catalog_buyer_question_does_not_start_trade_in(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(
        object(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="used:iphone-16-pro-max-256",
            name="iPhone 16 Pro Max",
            category="Celular",
            capacity="256 GB",
            color="TITÂNIO PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=5200,
            battery_health=100,
            search_text="iphone 16 pro max 256 gb titanio preto celular seminovo",
        ),
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {
            "role": "assistant",
            "content": (
                "Encontrei iPhone 16 128 GB e iPhone 16 Pro Max 256 GB "
                "disponíveis no catálogo."
            ),
        }
    ]
    text = "Tenho um iPhone 13 Pro Max. Quanto custa o iPhone 16 Pro Max?"

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply != TRADE_IN_FORM
    assert decision.product_references == ["used:iphone-16-pro-max-256"]
    assert "R$ 5.200,00" in decision.reply


@pytest.mark.asyncio
async def test_catalog_selection_after_wrong_form_does_not_resume_trade_in(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            object(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Boa tarde, tudo bem?"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
        {
            "role": "user",
            "content": "Gostaria de conhecer um pouco mais dos modelos que vcs tem pra venda do iPhone 15",
        },
        {"role": "assistant", "content": TRADE_IN_FORM},
        {"role": "user", "content": "Eu quero ver os que vcs tem a venda"},
        {
            "role": "assistant",
            "content": "Não encontrei opções cadastradas no momento.",
        },
        {"role": "user", "content": "Se você tiver algo do 16 pode mandar também!"},
        {
            "role": "assistant",
            "content": (
                "iPhone 16 seminovos disponíveis: 128GB, preto — R$ 3.630 | "
                "bateria 88%; 256GB, preto — R$ 3.850 | bateria 88%."
            ),
        },
    ]
    text = (
        "* 128GB, preto — R$ 3.630 | bateria 88%\n"
        "* 256GB, preto — R$ 3.850 | bateria 88%"
    )

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False

    decision = await service.respond(text, history=history)

    assert decision.reply != TRADE_IN_FORM
    assert "lista de avaliação" not in decision.reply.lower()
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_iphone_availability_question_with_battery_does_not_start_trade_in(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(object(), settings, cache_path=tmp_path / "inventory.json")
    cache.items = [
        InventoryItem(
            external_id="used:iphone-16-pro-max-256-battery-92",
            name="iPhone 16 Pro Max",
            category="Celular",
            capacity="256 GB",
            color="TITÂNIO PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=5200,
            battery_health=92,
            search_text="iphone 16 pro max 256 gb titanio preto celular seminovo bateria 92",
        ),
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    text = (
        "Esse modelo do iPhone 16 pro max com 256gb, bateria 92%, "
        "está disponível ainda?"
    )

    assert is_trade_in_request(text) is False

    decision = await service.respond(
        text,
        history=[
            {"role": "user", "content": "Bom dia"},
            {
                "role": "assistant",
                "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
            },
            {"role": "user", "content": "Tudo bem??"},
            {
                "role": "assistant",
                "content": "Bom diaa! Tudo bem por aqui. E com você? Como posso te ajudar?",
            },
        ],
    )

    assert decision.reply != TRADE_IN_FORM
    assert decision.product_references == ["used:iphone-16-pro-max-256-battery-92"]
    assert "dispon" in decision.reply.lower()


@pytest.mark.asyncio
async def test_looking_at_iphone_14_stays_in_catalog_after_greeting(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(
        object(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="used:iphone-14-128",
            name="iPhone 14",
            category="Celular",
            capacity="128 GB",
            color="PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=2200,
            battery_health=90,
            search_text="iphone 14 128 gb preto celular seminovo",
        ),
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "Oii bom dia. Tudo bem?"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
    ]
    text = "Gostaria de dar uma olhada no iPhone 14"

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False
    assert decision.handoff is False
    assert decision.reply != TRADE_IN_FORM
    assert decision.reply.startswith("Encontrei estas opções:")
    assert "iPhone 14" in decision.reply
    assert "R$ 2.200,00" in decision.reply
    assert decision.product_references == []
    assert decision.image_urls == []

    entry_offer = "Quero dar meu iPhone 14 de entrada"
    entry_decision = await service.respond(entry_offer)

    assert is_trade_in_request(entry_offer) is True
    assert entry_decision.handoff is False
    assert entry_decision.reply == TRADE_IN_FORM
    assert entry_decision.product_references == []
    assert entry_decision.image_urls == []


@pytest.mark.asyncio
async def test_explicit_device_entry_overrides_catalog_price_question(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "assistant",
            "content": "Encontrei iPhone 16 disponível no catálogo.",
        }
    ]
    text = "Tenho um iPhone 13. Quanto ficaria o iPhone 16 dando ele?"

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is True

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []


@pytest.mark.asyncio
async def test_ios_upgrade_after_catalog_does_not_start_trade_in(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "assistant",
            "content": "Encontrei iPhone 16 Pro Max disponível no catálogo.",
        }
    ]
    text = "Como faço upgrade do iOS no meu iPhone 13 Pro Max?"

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply != TRADE_IN_FORM


@pytest.mark.asyncio
async def test_updating_owned_iphone_for_catalog_upgrade_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "assistant",
            "content": "Encontrei iPhone 16 Pro Max disponível no catálogo.",
        }
    ]
    text = "Quero atualizar meu aparelho e fazer um upgrade. Tenho o iPhone 13 Pro Max."

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is True

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []


@pytest.mark.asyncio
async def test_explicit_battery_repair_after_catalog_remains_technical_assistance(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "assistant",
            "content": "Encontrei iPhone 16 Pro Max disponível no catálogo.",
        }
    ]
    text = "Como seria pra fazer um upgrade? Tenho o 13 Pro Max e quero trocar a bateria."

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False

    decision = await service.respond(text, history=history)

    assert decision.handoff is True
    assert decision.reply != TRADE_IN_FORM
    assert "assistência técnica" in decision.reply.lower()


@pytest.mark.asyncio
async def test_upgrade_interest_does_not_override_battery_repair_request(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Tenho um iPhone 15 Pro e estou querendo um 17 Pro; quanto custa trocar a bateria do 15?"

    assert is_trade_in_request(text) is False

    decision = await service.respond(text)

    assert decision.reply == TECHNICAL_ASSISTANCE_REPLY
    assert decision.handoff is True


@pytest.mark.asyncio
async def test_batched_16_pro_entry_offer_with_battery_returns_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Você aceitam 16 pro 91% bateria Preto zerado\nEntrada"

    decision = await service.respond(
        text,
        history=[
            {"role": "user", "content": "Qual valor do iPhone 17 pro?"},
            {
                "role": "assistant",
                "content": (
                    "Sim 😊 Encontrei estas opções de iPhone 17 Pro disponíveis:\n"
                    "• iPhone 17 Pro — Laranja-cósmico | Azul-intenso | Prateado — "
                    "512 GB — NOVO LACRADO"
                ),
            },
        ],
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_part_payment_offer_with_bare_iphone_model_and_battery_health_returns_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Vocês trabalham com iPhone como parte do pagamento? "
        "Tenho um 13 com 85% de saúde de bateria. Original, nunca aberto, comprei novo"
    )

    decision = await service.respond(
        text,
        history=[
            {"role": "user", "content": "Bom dia"},
            {"role": "assistant", "content": "Bom dia! 😊 Como posso ajudar?"},
        ],
    )

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_detailed_owned_iphone_profile_without_exchange_words_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Tenho um iPhone 13 promax, 128gb, 88 de saúde de bateria, na cor dourada "
        "e sem avarias ou marcas de uso."
    )

    decision = await service.respond(
        text,
        history=[
            {"role": "user", "content": "Olá, tudo bem?"},
            {
                "role": "assistant",
                "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
            },
            {"role": "assistant", "content": "Olá! Tudo bem? 😊 Como posso ajudar?"},
        ],
    )

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_detailed_owned_iphone_with_replaced_screen_and_battery_after_catalog_sends_evaluation_form(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Tenho um iPhone 14 Pro 128gb dourado, bateria está 100% troquei faz uns dois "
        "meses, a tela foi trocado mas coloquei tela OLED do mesmo padrão da original, "
        "está em perfeita condição não tem arranhado, quebrado nada, somente aparece "
        "no histórico de peças e serviço do aparelho que foi trocado a tela e bateria"
    )
    history = [
        {"role": "user", "content": "Está disponível ainda?"},
        {
            "role": "assistant",
            "content": (
                "Boa tarde! Tudo bem 😊 O iPhone 14 Pro Max 128 GB Preto Espacial "
                "seminovo aparece disponível para venda no momento. Está por R$ 3.080 "
                "e tem 82% de saúde da bateria. O estoque pode mudar. Quer saber mais "
                "alguma coisa?"
            ),
        },
    ]

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_trade_in_request(text) is True
    assert is_trade_in_context_request(text, history) is True
    assert is_parts_buyback_request(text) is False


@pytest.mark.asyncio
async def test_complete_iphone_profile_with_explicit_repair_request_after_catalog_stays_out_of_evaluation(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Tenho um iPhone 14 Pro 128gb dourado, bateria está 100% troquei faz uns dois "
        "meses, a tela foi trocado mas coloquei tela OLED do mesmo padrão da original, "
        "está em perfeita condição não tem arranhado, quebrado nada. Preciso trocar "
        "a bateria."
    )
    history = [
        {
            "role": "assistant",
            "content": (
                "O iPhone 14 Pro Max 128 GB Preto Espacial seminovo está disponível "
                "por R$ 3.080 e tem 82% de saúde da bateria."
            ),
        }
    ]

    decision = await service.respond(text, history=history)

    assert decision.handoff is True
    assert decision.reply != TRADE_IN_FORM
    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False


@pytest.mark.asyncio
async def test_store_purchased_iphone_12_with_trade_intent_and_battery_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Boa tarde tudo bem? Eu comprei um iPhone 12 de 128gb com vcs e estava pensando em trocar por outro, "
        "ele está fom 76% de bateria, coloquei uma película de privadade (contém riscos mas é na película) "
        "tenho o carregador original da Apple e outro que vocês me deram e duas capinhas, fora uma película "
        "reserva e a caixa de vocês na época que comprei."
    )

    decision = await service.respond(
        text,
        image_description="O cliente enviou fotos do iPhone 12 que comprou na loja.",
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []


@pytest.mark.asyncio
async def test_iphone_12_trade_budget_followup_after_photo_handoff_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    device_message = (
        "Boa tarde tudo bem? Eu comprei um iPhone 12 de 128gb com vcs e estava pensando em trocar por outro, "
        "ele está fom 76% de bateria, coloquei uma película de privadade (contém riscos mas é na película) "
        "tenho o carregador original da Apple e outro que vocês me deram e duas capinhas, fora uma película "
        "reserva e a caixa de vocês na época que comprei."
    )
    history = [
        {"role": "user", "content": device_message},
        {
            "role": "assistant",
            "content": (
                "Não consigo confirmar esse detalhe físico somente pelas fotos. "
                "Vou encaminhar sua pergunta para um atendente verificar o estado do aparelho."
            ),
        },
    ]

    decision = await service.respond(
        "Poderia me passar qual seria o orçamento se eu fosse trocar por alguns modelos?",
        history=history,
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []


@pytest.mark.asyncio
async def test_owned_iphone_profile_does_not_turn_new_model_price_question_into_trade_in(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Eu comprei um iPhone 12 de 128GB com 76% de bateria. Quanto custa um iPhone 17 Pro?"

    decision = await service.respond(text)

    assert is_trade_in_request(text) is False
    assert decision.reply != TRADE_IN_FORM


@pytest.mark.asyncio
async def test_negated_trade_in_followup_does_not_send_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": "Eu comprei um iPhone 12 de 128GB, estou pensando em trocar por outro e ele tem 76% de bateria.",
        },
        {
            "role": "assistant",
            "content": "Não consigo confirmar esse detalhe físico pelas fotos; vou encaminhar para um atendente.",
        },
    ]
    text = "Não vou trocar por outro agora."

    decision = await service.respond(text, history=history)

    assert is_trade_in_context_request(text, history) is False
    assert decision.reply != TRADE_IN_FORM


@pytest.mark.asyncio
async def test_repair_followup_after_trade_in_context_remains_technical_assistance(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": "Eu comprei um iPhone 12 de 128GB, estou pensando em trocar por outro e ele tem 76% de bateria.",
        },
        {
            "role": "assistant",
            "content": "Não consigo confirmar esse detalhe físico pelas fotos; vou encaminhar para um atendente.",
        },
    ]
    text = "Na troca da bateria do meu iPhone 12, qual é o prazo?"

    decision = await service.respond(text, history=history)

    assert is_trade_in_context_request(text, history) is False
    assert decision.reply != TRADE_IN_FORM
    assert "assistência técnica" in decision.reply.lower()


@pytest.mark.asyncio
async def test_payment_method_only_entry_followup_does_not_send_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": "Eu comprei um iPhone 12 de 128GB, estou pensando em trocar por outro e ele tem 76% de bateria.",
        },
        {
            "role": "assistant",
            "content": "Não consigo confirmar esse detalhe físico pelas fotos; vou encaminhar para um atendente.",
        },
    ]
    text = "Como entrada, posso pagar no PIX?"

    decision = await service.respond(text, history=history)

    assert is_trade_in_context_request(text, history) is False
    assert decision.reply != TRADE_IN_FORM


@pytest.mark.asyncio
async def test_owned_iphone_price_question_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Deixa eu te perguntar, quanto vocês estão pagando pelo IPhone 15 pro 128gb "
        "com a saúde da bateria 86%, tudo original sem nenhum defeito?"
    )
    history = [
        {"role": "user", "content": "Oi! Boa tarde, tudo bem?"},
        {
            "role": "assistant",
            "content": "Oi! Boa tarde 😊 Tudo bem, e com você? Como posso ajudar?",
        },
        {"role": "user", "content": "Tudo bem também!"},
        {"role": "assistant", "content": "Que bom! 😊 Como posso te ajudar hoje?"},
    ]

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert "assistência técnica" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_fragmented_iphone_trade_profile_with_purchase_origin_sends_evaluation_form(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Oii"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
        {"role": "user", "content": "Tudo bom?"},
        {"role": "user", "content": "Dx eu perguntar"},
        {"role": "user", "content": "Quanto vcs pagam num 17 pro"},
        {"role": "user", "content": "256gb"},
        {"role": "user", "content": "Nenhum defeito"},
        {"role": "user", "content": "Nada trocado"},
        {"role": "user", "content": "Caixa e nota"},
    ]
    text = "Comprei na Itália"

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_trade_in_context_request(text, history) is True


@pytest.mark.asyncio
async def test_conditional_buyback_price_question_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(
        object(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-16-pro-256-desert",
            name="iPhone 16 Pro",
            category="Celular",
            capacity="256 GB",
            color="TITÂNIO DESERTO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=4320,
            battery_health=87,
            search_text="iphone 16 pro 256 gb titanio deserto celular seminovo",
        )
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    text = "Quanto vocês pagariam num iPhone 16 pro com 90% de bateria 128gb"

    decision = await service.respond(text)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False


@pytest.mark.asyncio
async def test_device_offer_with_no_parts_or_damage_returns_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Aceita um iPhone 14 azul claro, 82% de bateria sem troca de peças nem avaria."

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert "assistência técnica" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_upgrade_request_with_battery_and_camera_details_returns_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Olá, tudo bem? 😊 Gostaria de consultar a possibilidade de fazer um upgrade para o "
        "iPhone 17 Pro Max, 256 GB, na cor laranja-cósmico. Tenho um iPhone 16 Pro Max, "
        "256 GB, branco, em estado impecável, sou a única dona. O aparelho está com 90% "
        "de saúde da bateria e possui película na parte frontal, traseira e nas lentes das "
        "câmeras. Gostaria de saber quanto vocês avaliam o meu aparelho na troca e qual seria "
        "a diferença a pagar no upgrade. Obrigada! 😊"
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_two_iphone_buyback_listing_is_not_classified_as_parts(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Bom dia estou vendendo 2 iphones, vocês compram para revenda?\n"
        "15 128gb preto - sem nenhum detalhe, bateria 100% original e garantia apple até 31/11/2026 - possui caixinha\n"
        "14 128gb azul - unico detalhe é um pequeno trinco parte inferior esquerda traseira, bateria 79% - não possui caixinha"
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert "Não compramos peças avulsas" not in decision.reply


@pytest.mark.asyncio
async def test_complete_device_offer_with_photo_returns_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Queria saber se vcs pegam iPhone 17\n"
        "17 com caixa 2 meses de uso\n"
        "256gb 100% bateria\n"
        "Impecável\n"
        "Quanto vcs pagam?"
    )

    decision = await service.respond(
        text,
        image_description="Foto de um iPhone 17 completo dentro da caixa.",
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert "Não compramos peças avulsas" not in decision.reply


@pytest.mark.asyncio
async def test_part_payment_offer_with_replaced_battery_returns_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Estou pensando em trocar de telefone e gostaria de saber se vocês pegam o telefone antigo "
        "como parte de pagamento, vou te mandar as especificações\n"
        "iPhone 12 Pro, 128Gb\n"
        "Trocado somente a bateria esse ano"
    )

    decision = await service.respond(
        text,
        history=[
            {"role": "user", "content": "Olá, bom dia"},
            {"role": "assistant", "content": "Olá, bom dia! 😊 Como posso ajudar?"},
        ],
    )

    assert is_parts_buyback_request(text) is False
    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_contextual_device_offer_after_catalog_reply_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    device_details = (
        "Então eu tenho um iPhone 16 128 nunca aberto sem estrico de peça "
        "só a tampa traseira quebrada em t caixa tudo"
    )
    current_message = "Queria ver se n pegava ele e me dava uma volta"
    history = [
        {
            "role": "assistant",
            "content": (
                "Temos iPhone 14 Pro Max seminovos disponíveis:\n"
                "• 128GB, preto espacial, bateria 85% — R$ 3.450\n"
                "• 256GB, preto espacial, bateria 90% — R$ 3.600"
            ),
        },
        {"role": "user", "content": device_details},
    ]
    image_description = (
        "Descrição visual da imagem recebida: fotos de um iPhone 16 azul completo, "
        "com a tampa traseira quebrada."
    )

    decision = await service.respond(
        current_message,
        history=history,
        image_description=image_description,
    )

    assert is_trade_in_context_request(
        f"{current_message} {image_description}", history
    ) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert "assistência técnica" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_bare_iphone_as_part_of_value_after_catalog_reply_sends_evaluation_form(
    tmp_path,
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "oi boa tarde"},
        {"role": "assistant", "content": "Boa tarde! Como posso ajudar?"},
        {"role": "user", "content": "vc tem o iphone 16e"},
        {
            "role": "assistant",
            "content": (
                "Encontrei estas opções de IPHONE 16E disponíveis: "
                "IPHONE 16E — PRETO — 128GB — SEMINOVO — R$ 2.610,00 | Bat: 100%"
            ),
        },
    ]
    text = "aceita o 13 como parte do valor?"

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []

    cash_question = "Aceita R$ 13 como parte do valor?"
    assert is_trade_in_context_request(cash_question, history) is False
    cash_decision = await service.respond(cash_question, history=history)
    assert cash_decision.reply != TRADE_IN_FORM

    buyer_question = "Tem o iPhone 13?"
    assert is_trade_in_context_request(buyer_question, history) is False
    buyer_decision = await service.respond(buyer_question, history=history)
    assert buyer_decision.reply != TRADE_IN_FORM


@pytest.mark.asyncio
async def test_grouped_tem_interesse_offer_returns_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Boa noite\n"
        "Tem interesse em comprar um iPhone 16 e 256gb\n"
        "Tá na garantia ainda\n"
        "Comprei dia 30 de novembro 2025 está 99% de saúde da bateria\n"
        "Não tem nenhum detalhe não tem nenhum defeito\n"
        "Está com película de vidro e capinha\n"
        "Face ID funciona td top o celular\n"
        "Tem caixa e o negócio de tira o chip\n"
        "Nunca foi trocado peça nada\n"
        "Qual valor paga?",
        image_description="Descrição visual da imagem recebida: fotos de um iPhone 16.",
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_processor_hands_off_only_after_filled_trade_in_form():
    settings = Settings(
        database_url="sqlite:///:memory:",
        openai_api_key=None,
        admin_phones="5541990000000",
        outbound_mode="disabled",
    )
    runtime = build_runtime(settings, offline=True)
    customer = "5511999999999"
    admin = "5541990000000"
    try:
        await runtime.processor.process_payload(
            {
                "messageId": "trade-1",
                "phone": customer,
                "text": {"message": "Aceita meu celular como parte do pagamento?"},
            }
        )
        first_status = runtime.repository.get_conversation(customer).status
        await runtime.processor.process_payload(
            {
                "messageId": "trade-2",
                "phone": customer,
                "text": {
                    "message": (
                        "Qual modelo de iPhone?\nR: iPhone 13\nGb: 128\nCor: azul\n"
                        "Marcas de uso?\nR: algumas\nRiscos na tela?\nR: um apenas\n"
                        "Tem algo quebrado/defeituoso?\nR: não\n"
                        "Possui algo que já foi trocado ou feito algum reparo?\nR: não\n"
                        "É desbloqueado chip todas operadoras?\nR: sim\n"
                        "Qual a % da Saúde da bateria?\nR: 71%\n"
                        "Valor que pretende no seu usado?\nR: 1.500\n"
                        "Ainda tem garantia Apple?\nR: não"
                    )
                },
            }
        )
        conversation = runtime.repository.get_conversation(customer)
        admin_messages = runtime.repository.recent_messages(admin, limit=5)
    finally:
        await runtime.aclose()

    assert first_status == "bot_active"
    assert conversation is not None and conversation.status == "human_pending"
    notifications = [item["content"] for item in admin_messages if item["role"] == "assistant"]
    assert len(notifications) == 1
    assert "R: 71%" in notifications[0]


def test_trade_in_context_detector_matches_abbreviated_model_followup():
    history = [
        {"role": "user", "content": "Quanto esta o iPhone 17 Pro Max?"},
        {
            "role": "assistant",
            "content": "iPhone 17 Pro Max por R$ 7.800. Qual capacidade voce deseja?",
        },
    ]

    assert is_trade_in_context_request("Tenho 14 quantos sera ficaria dai?", history)
    assert not is_trade_in_context_request("Tenho 14 anos, quanto falta?", history)


@pytest.mark.asyncio
async def test_device_details_after_trade_in_question_send_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": (
                "Gostaria de saber se vocês pegam um iPhone 11 Pro 256G cinza "
                "na compra de outro iPhone de vocês"
            ),
        },
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
    ]
    details = (
        "Câmeras ok\nFace id ok\n72% de bateria\nAproximação ok\n"
        "Telas com marcas de uso"
    )

    decision = await service.respond(details, history=history)

    assert is_trade_in_context_request(details, history)
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_trade_in_context_followup_sends_form_without_handoff(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Tenho 14 quantos sera ficaria dai?",
        history=[
            {"role": "user", "content": "Quanto esta o iPhone 17 Pro Max?"},
            {
                "role": "assistant",
                "content": "iPhone 17 Pro Max por R$ 7.800. Qual capacidade voce deseja?",
            },
        ],
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_device_answer_to_trade_in_offer_question_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Oii, vocês pegam na troca?"},
        {
            "role": "assistant",
            "content": (
                "Oii! Sim, aceitamos aparelhos da Apple na troca, mediante avaliação. "
                "A lista de avaliação precisa ser preenchida. "
                "Qual aparelho Apple você quer oferecer?"
            ),
        },
    ]

    decision = await service.respond("iphone 15 128gb", history=history)

    assert is_trade_in_context_request("iphone 15 128gb", history) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_model_answer_with_article_after_trade_in_question_sends_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": "Queria ver para trocar o celular da minha mãe com vocês!",
        },
        {
            "role": "assistant",
            "content": (
                "Fazemos avaliação para troca, mas aceitamos somente aparelhos da Apple. "
                "Qual é o modelo do celular da sua mãe? Para avaliar, também é necessário "
                "preencher uma lista de avaliação."
            ),
        },
    ]

    decision = await service.respond("É um iPhone 14, 128gb!", history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_model_confirmation_after_trade_in_question_sends_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Vocês aceitam 16 na troca?"},
        {
            "role": "assistant",
            "content": (
                "Sim 😊 Aceitamos aparelhos Apple na troca, mediante avaliação. "
                "Para o seu iPhone 16, é necessário preencher o formulário de avaliação. "
                "Você pode me confirmar se é iPhone 16, 16 Plus, 16 Pro ou 16 Pro Max?"
            ),
        },
    ]

    decision = await service.respond("iPhone 16", history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_device_answer_to_catalog_question_does_not_send_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Quero comprar um seminovo."},
        {
            "role": "assistant",
            "content": "Claro! Qual aparelho Apple você quer comprar?",
        },
    ]

    decision = await service.respond("iphone 15 128gb", history=history)

    assert is_trade_in_context_request("iphone 15 128gb", history) is False
    assert decision.reply != TRADE_IN_FORM


@pytest.mark.asyncio
async def test_trade_in_confirmation_sends_form_without_handoff(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Ok",
        history=[
            {
                "role": "assistant",
                "content": (
                    "Voce quer dar seu iPhone 14 como parte do pagamento? "
                    "A avaliacao depende do estado. Vou encaminhar para um atendente."
                ),
            }
        ],
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_owned_iphone_for_sale_returns_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond("Tenho um iPhone 11 Pro Max para vender.")

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert "Qual modelo de iPhone?" in decision.reply


@pytest.mark.asyncio
async def test_bare_iphone_model_used_as_entry_after_catalog_reply_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-13-rosa-128",
            name="iPhone 13",
            category="Celular",
            capacity="128 GB",
            color="ROSA",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=1730,
            battery_health=100,
            source="mercado_phone",
            search_text="iphone 13 128 gb rosa celular seminovo",
        )
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": "Oi, queria saber quanto que tá o iPhone 13"},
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
            "role": "assistant",
            "content": (
                "Oii! Temos iPhone 13 seminovo 128GB: Estelar por R$ 1.700 "
                "(bateria 84%) e Rosa por R$ 1.730 (bateria 100%)."
            ),
        },
    ]
    text = "Se eu der o 11 de entrada fica quanto?"

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is True
    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []

    cash_entry = "Se eu der R$ 1.100 de entrada fica quanto?"
    assert is_trade_in_context_request(cash_entry, history) is False
    cash_decision = await service.respond(cash_entry, history=history)
    assert cash_decision.handoff is False
    assert "Entrada à vista: R$ 1.100,00" in cash_decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("caption", "expected_reply"),
    [
        ("Boa tarde , vocês compra iPhone 14 Pro Max 256 ?", TRADE_IN_FORM),
        ("Boa tarde, vocês compram tela de iPhone 14 Pro Max?", PARTS_BUYBACK_REPLY),
    ],
)
async def test_buyback_target_in_photo_caption_takes_priority(tmp_path, caption, expected_reply):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Qual valor do iPhone 17 Pro Max 256?"},
        {"role": "assistant", "content": "Temos iPhone 17 Pro Max lacrado de 256 GB."},
        {"role": "assistant", "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?"},
    ]
    decision = await service.respond(
        caption,
        history=history,
        image_description="Descrição visual da imagem recebida: tela e bateria de um iPhone.",
    )

    assert decision.reply == expected_reply
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_repassar_complete_iphone_with_battery_photo_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Quero repassar meu iPhone 15\n"
        "Tá zerado original nunca troquei nenhuma peça! Sem arranhão ou quebrado.\n"
        "Ele é verde 126g"
    )
    image_description = (
        "Descrição visual da imagem recebida: tela de saúde da bateria do iPhone com "
        "capacidade máxima de 87%, 864 ciclos, fabricação em outubro de 2023 e "
        "primeiro uso em julho de 2024."
    )
    request_context = f"{text} {image_description}"

    assert is_trade_in_request(request_context) is True
    assert is_parts_buyback_request(request_context) is False

    decision = await service.respond(text, image_description=image_description)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert "assistência técnica" not in decision.reply.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("separate_messages", [True, False])
async def test_owned_iphone_trade_down_to_smaller_model_sends_evaluation_form(
    tmp_path, separate_messages
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    if separate_messages:
        history = [
            {"role": "user", "content": "Olá"},
            {"role": "user", "content": "Gostaria de saber uma informação"},
            {"role": "user", "content": "Tenho um 16 pro max"},
            {"role": "user", "content": "Novo praticamente"},
            {"role": "user", "content": "Gostaria de troca em um menor"},
        ]
        text = "Faz isso?"
    else:
        history = None
        text = (
            "Olá\nGostaria de saber uma informação\nTenho um 16 pro max\n"
            "Novo praticamente\nGostaria de troca em um menor\nFaz isso?"
        )

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []


def test_smaller_model_catalog_question_without_owned_device_stays_out_of_trade_in():
    assert is_trade_in_request("Gostaria de trocar por um modelo menor") is False


@pytest.mark.asyncio
async def test_owned_iphone_exchange_for_newer_model_returns_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Olá, tudo bem? Me chamo Raweny, tenho um iPhone 13 e queria trocar por um mais novo"

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_owned_iphone_trade_to_bare_model_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Oi eu tenho um iPhone 11 que nunca foi aberto e gostaria de trocar pelo 13 quanto fica"
    )

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_short_request_to_send_pending_evaluation_returns_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": (
                "Oi eu tenho um iPhone 11 que nunca foi aberto e gostaria de trocar pelo 13 quanto fica"
            ),
        },
        {
            "role": "assistant",
            "content": (
                "Pode ser! Temos um iPhone 14 seminovo, vermelho, 128GB, por R$ 1.920. "
                "Para calcular a diferença na troca, seu iPhone 11 precisa passar por avaliação; "
                "a lista de avaliação deve ser preenchida. Sem essa avaliação, não consigo "
                "informar o valor da troca."
            ),
        },
        {"role": "user", "content": "Ah entendi"},
        {
            "role": "assistant",
            "content": (
                "Isso 😊 Para avaliar seu iPhone 11 e calcular a diferença, é necessário "
                "preencher a lista de avaliação do aparelho. Depois que você enviar os "
                "dados preenchidos, encaminho para um atendente."
            ),
        },
    ]

    decision = await service.respond("Pode me enviar", history=history)

    assert is_pending_trade_in_form_send_request("Pode me enviar", history) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False


def test_short_request_to_send_without_pending_evaluation_context_stays_unmatched():
    history = [
        {"role": "user", "content": "Quero comprar um iPhone 14 seminovo."},
        {
            "role": "assistant",
            "content": "Temos um iPhone 14 seminovo vermelho, 128GB, por R$ 1.920.",
        },
    ]

    assert is_pending_trade_in_form_send_request("Pode me enviar", history) is False


@pytest.mark.asyncio
async def test_owned_iphone_12_orcamento_for_16_pro_returns_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Bom dia, tudo bem?\n"
        "Estou fazendo alguns orçamentos para trocar meu celular\n"
        "Tenho um iPhone 12 hoje, penso em trocar para um 16 Pro"
    )

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.product_references == []


@pytest.mark.asyncio
async def test_owned_iphone_15_pro_upgrade_to_17_pro_max_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Eu gostaria de ver quanto fica pra trocar o meu iPhone 15 pro bo 17 pro Max"

    decision = await service.respond(text)

    assert is_trade_in_request(text) is True
    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_iphone_15_pro_max_upgrade_research_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "To querendo mês que vem troca de celular e to fazendo uma pesquisa 😉\n"
        "Vocês pegam celular e se sim eu tenho um 15 pro Max.\n"
        "Saúde da bateria 82%\n"
        "Eu estou querendo 17 pro ou 17 pro Max, menos o laranja, quanto sairia a diferença.\n"
        "Se fosse no pix qual é a diferença e se fosse no crédito como funciona a parcela por favor 🥺"
    )
    history = [
        {"role": "user", "content": "Oie, bom dia, tudo bem?"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
    ]

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert is_parts_buyback_request(text) is False
    assert is_trade_in_request(text) is True


@pytest.mark.asyncio
async def test_available_target_before_detailed_iphone_offer_sends_catalog_and_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(
        object(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-16-pro-max-256-battery-92",
            name="iPhone 16 Pro Max",
            category="Celular",
            capacity="256 GB",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=4840,
            battery_health=92,
            source="mercado_phone",
            search_text="iphone 16 pro max 256 gb seminovo bateria 92%",
        )
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    text = (
        "Sobre o 16 Pro Max com 92% esta disponivel? Dando um iPhone 15 Pro Max "
        "256gb bateria 89% Branco, sem avarias. Qual seria a diferenca pra "
        "parcelar no cartao?"
    )

    decision = await service.respond(text)

    target = trade_in_catalog_target(text)
    assert target is not None
    assert target.lower() == "iphone 16 pro max com 92%"
    assert is_trade_in_request(text) is True
    assert decision.reply.endswith(TRADE_IN_FORM)
    assert "iPhone 16 Pro Max" in decision.reply
    assert decision.product_references == ["iphone-16-pro-max-256-battery-92"]
    assert decision.handoff is False


@pytest.mark.asyncio
@pytest.mark.parametrize("has_requested_capacity", [True, False])
async def test_quoted_trade_in_preserves_target_capacity(tmp_path, has_requested_capacity):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(object(), settings, cache_path=tmp_path / "inventory.json")
    capacities = (128, 256) if has_requested_capacity else (128,)
    cache.items = [
        InventoryItem(
            external_id=f"iphone-16-{capacity}",
            name="iPhone 16",
            category="Celular",
            capacity=f"{capacity} GB",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3990,
            battery_health=92,
            source="mercado_phone",
            search_text=f"iphone 16 {capacity} gb seminovo",
        )
        for capacity in capacities
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    text = (
        "Boa noite ,pega por quanto o iPhone 12pro Max 128 bateria 76% nunca "
        "aberto cor branco ,impecável,na troca de um iPhone 16 256"
    )

    decision = await service.respond(text)

    assert decision.reply.endswith(TRADE_IN_FORM)
    assert "iPhone 16" in decision.reply
    assert "256GB" in decision.reply.replace(" ", "")
    assert "Lista completa" not in decision.reply
    assert ("não localizei" in decision.reply.lower()) is not has_requested_capacity
    assert decision.product_references == (
        ["iphone-16-256"] if has_requested_capacity else []
    )
    assert decision.handoff is False


def test_valuation_trade_target_respects_explicit_exchange_negation():
    text = "Pega por quanto o meu iPhone 12? Não quero usar na troca de um iPhone 16."

    assert trade_in_catalog_target(text) is None


@pytest.mark.asyncio
async def test_question_about_evaluation_fields_resends_form_in_trade_in_context(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Sobre o 16 Pro Max com 92% esta disponivel? Dando um iPhone 15 Pro Max "
        "256gb bateria 89% Branco, sem avarias. Qual seria a diferenca pra "
        "parcelar no cartao?"
    )
    history = [
        {"role": "user", "content": text},
        {
            "role": "assistant",
            "content": (
                "O iPhone 16 Pro Max de 256 GB, com 92% de bateria, esta disponivel. "
                "Para calcular a diferenca, seu iPhone 15 Pro Max precisa passar "
                "por avaliacao. A lista de avaliacao precisa ser preenchida."
            ),
        },
        {"role": "user", "content": "Entendi, mas voce tem uma media?"},
        {
            "role": "assistant",
            "content": (
                "Nao consigo passar uma media sem avaliar o iPhone 15 Pro Max. "
                "Se puder, envie os dados solicitados na lista de avaliacao."
            ),
        },
    ]

    decision = await service.respond("Quais sao os dados?", history=history)

    assert is_trade_in_context_request("Quais sao os dados?", history) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False


def test_question_about_evaluation_fields_without_trade_in_context_stays_unmatched():
    history = [
        {"role": "user", "content": "Quero comprar um iPhone 16 Pro Max."},
        {
            "role": "assistant",
            "content": "Claro! Qual capacidade você deseja?",
        },
    ]

    assert is_trade_in_context_request("Quais sao os dados?", history) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "image_description"),
    [
        (
            "",
            "Descrição visual da imagem recebida: lateral de um iPhone 14 Pro "
            "com a tela levemente levantada após troca da bateria.",
        ),
        ("É o Pro", None),
    ],
)
async def test_pending_evaluation_details_followup_sends_form_before_repair_routing(
    tmp_path,
    text,
    image_description,
):
    settings = Settings(openai_api_key=None, google_sheets_enabled=False)
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Consegue avaliar meu iPhone, por favor?"},
        {
            "role": "assistant",
            "content": "Consigo sim. Complete a mensagem com o modelo do aparelho, por favor.",
        },
        {"role": "user", "content": "Troquei a bateria por uma paralela."},
        {
            "role": "assistant",
            "content": (
                "Vou considerar a bateria trocada na avaliação. Não consigo confirmar "
                "se é um iPhone 14 Pro ou 14 Pro Max. Você sabe o modelo exato e a "
                "capacidade de armazenamento?"
            ),
        },
    ]

    decision = await service.respond(
        text,
        history=history,
        image_description=image_description,
    )

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []


@pytest.mark.asyncio
async def test_explicit_battery_repair_question_stays_technical_during_pending_evaluation(
    tmp_path,
):
    settings = Settings(openai_api_key=None, google_sheets_enabled=False)
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "assistant",
            "content": (
                "Vou considerar a bateria trocada na avaliação. Não consigo confirmar "
                "se é um iPhone 14 Pro ou 14 Pro Max. Você sabe o modelo exato e a "
                "capacidade de armazenamento?"
            ),
        }
    ]

    decision = await service.respond(
        "Quanto custa trocar a bateria do meu iPhone 14 Pro?",
        history=history,
        image_description="Descrição visual da imagem recebida: lateral de um iPhone 14 Pro.",
    )

    assert decision.handoff is True
    assert decision.reply == TECHNICAL_ASSISTANCE_REPLY


@pytest.mark.asyncio
async def test_discount_for_delivering_old_phone_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Vocês dão desconto se entregar o celular antigo?"
    history = [
        {
            "role": "assistant",
            "content": (
                "iPhone 17 - 256 GB - NOVO LACRADO - R$ 5.600,00\n"
                "iPhone 17 Air - 256 GB - NOVO LACRADO - R$ 5.800,00\n"
                "iPhone 17 Pro - 256 GB - NOVO LACRADO - R$ 6.900,00\n"
                "iPhone 17 Pro Max - 1 TB - NOVO LACRADO - R$ 10.300,00"
            ),
        }
    ]

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False

    decision = await service.respond(text, history=history)

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_trade_in_offer_with_screen_condition_returns_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond(
        "Bom dia, tudo bem? Eu gostaria de saber se vocês tem: "
        "Iphone 14 ou 15 PRO; Saúde da bateria + de 95%. "
        "E também gostaria de saber se vocês aceitam iphone na volta: "
        "Iphone 11, 128gb, Saúde da bateria 68%, Cor preta. "
        "Obs: tela com pequenos riscos, e parte de trás com um leve trincado."
    )

    assert decision.handoff is False
    assert decision.reply == TRADE_IN_FORM


@pytest.mark.asyncio
async def test_parts_buyback_question_declines_parts_without_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond("Compram peças?")

    assert decision.handoff is False
    assert decision.reply == (
        "Não compramos peças avulsas. Compramos somente produtos completos da Apple, "
        "mediante avaliação."
    )
    assert "forms.gle" not in decision.reply
    assert "lista de avaliação" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_two_iphone_upgrade_value_question_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "bom dia, estou fazendo uma pesquisa de valores, qual o melhor valor que voce "
        "consegue fazer para troca de 2 17 pro max 256 (prata e azul) garantia novembro "
        "por 2 18 pro max 256 (prata e preto)"
    )

    decision = await service.respond(text)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False


@pytest.mark.asyncio
async def test_warranty_followup_after_two_iphone_exchange_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    previous_offer = (
        "bom dia, estou fazendo uma pesquisa de valores, qual o melhor valor que voce "
        "consegue fazer para troca de 2 17 pro max 256 (prata e azul) garantia novembro "
        "por 2 18 pro max 256 (prata e preto)"
    )
    history = [
        {"role": "user", "content": previous_offer},
        {
            "role": "assistant",
            "content": "Produtos novos lacrados têm garantia de 1 ano pela Apple.",
        },
    ]
    text = "sim, o meu 17 ta com garantia novembro"

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_trade_in_context_request(text, history) is True


@pytest.mark.asyncio
async def test_batched_iphone_13_exchange_with_replaced_battery_and_screen_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "oi"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
        {"role": "user", "content": "tudo bem?"},
        {
            "role": "assistant",
            "content": "Oi! Tudo bem? 😊 Como posso te ajudar?",
        },
    ]
    text = "\n".join(
        (
            "queria ver",
            "se vocês pegam troca",
            "o meu é o 13",
            "mas tem a bateria e a tela trocada...",
        )
    )

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False


@pytest.mark.asyncio
async def test_abbreviated_iphone_13_buyback_offer_after_catalog_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": "Boa noite, tenho interesse no iPhone 16Pro que está no insta de vocês.",
        },
        {
            "role": "assistant",
            "content": (
                "Encontrei estas opções de IPHONE 16 PRO disponíveis: "
                "TITÂNIO DESERTO, 128GB, SEMINOVO, R$ 4.320,00, bateria 100%."
            ),
        },
    ]
    text = (
        "Tenho um 13 branco, sem marca de uso, 128g com 88% de bateria, "
        "por quanto vocês compram?"
    )

    decision = await service.respond(text, history=history)

    assert is_trade_in_context_request(text, history) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_loose_battery_buyback_after_iphone_catalog_stays_in_parts_flow(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "assistant",
            "content": "Opções de iPhone 16 Pro disponíveis: 128GB seminovo por R$ 4.320,00.",
        },
    ]

    decision = await service.respond("Vocês compram bateria de iPhone 13?", history=history)

    assert is_trade_in_context_request("Vocês compram bateria de iPhone 13?", history) is False
    assert decision.reply == PARTS_BUYBACK_REPLY
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_confirmation_after_abbreviated_iphone_13_offer_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "user",
            "content": "Boa noite, tenho interesse no iPhone 16Pro que está no insta de vocês.",
        },
        {
            "role": "assistant",
            "content": "Opções de IPHONE 16 PRO disponíveis: 128GB seminovo por R$ 4.320,00.",
        },
        {
            "role": "user",
            "content": (
                "Tenho um 13 branco, sem marca de uso, 128g com 88% de bateria, "
                "por quanto vocês compram?"
            ),
        },
        {"role": "assistant", "content": PARTS_BUYBACK_REPLY},
    ]

    decision = await service.respond(
        "Então vocês vão fazer a compra do iPhone?",
        history=history,
    )

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_detailed_owned_iphone_upgrade_in_whatsapp_message_sends_evaluation_form(
    tmp_path,
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(),
            settings,
            cache_path=tmp_path / "inventory.json",
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "bom dia!! vcs fazem upgrade de celular? meu atual é um iPhone 17 Pro Max "
        "256 GB em ótimo estado, sem avarias, com 84% de saúde da bateria e sem "
        "restrição de operadora (comprei fora) e garantia da apple até 25/12. e eu "
        "to querendo trocar pelo 18 pro max de 256gb!"
    )
    history = [
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        }
    ]

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False


@pytest.mark.asyncio
async def test_apple_purchase_source_does_not_turn_direct_model_interest_into_trade_in(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(
        object(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="used:iphone-18-pro-max-256",
            name="iPhone 18 Pro Max",
            category="Celular",
            capacity="256 GB",
            color="TITÂNIO PRETO",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=11500,
            battery_health=100,
            search_text="iphone 18 pro max 256 gb titanio preto celular seminovo",
        ),
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    text = (
        "Meu iPhone 17 Pro Max 256 GB está perfeito, comprei da Apple. "
        "Quero o iPhone 18 Pro Max."
    )

    decision = await service.respond(text)

    assert decision.handoff is False
    assert decision.reply != TRADE_IN_FORM
    assert is_trade_in_request(text) is False


@pytest.mark.asyncio
async def test_trade_in_upgrade_followup_uses_recent_owned_iphone_profile(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "oii bom dia, tudo bem?"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
        {
            "role": "user",
            "content": "eu tenho um 16 plus rosa, bateria 93%, funciona tudo, tem caixa",
        },
        {
            "role": "assistant",
            "content": (
                "Encontrei estas opções de IPHONE 16 PLUS disponíveis: "
                "iPhone 16 Plus — Ultramarino — 128 GB — seminovo — "
                "R$ 3.860,00 | bateria 100%."
            ),
        },
    ]
    text = "gostaria de saber quanto fica na troca p um 17 pro max"

    decision = await service.respond(text, history=history)

    assert is_trade_in_context_request(text, history) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []

    catalog_question = "Quanto custa o iPhone 17 Pro Max?"
    catalog_decision = await service.respond(catalog_question, history=history)

    assert is_trade_in_context_request(catalog_question, history) is False
    assert catalog_decision.handoff is False
    assert catalog_decision.reply != TRADE_IN_FORM


@pytest.mark.asyncio
async def test_upgrade_history_with_bare_owned_iphone_profile_sends_evaluation_form(
    tmp_path,
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "oii, tudo bem?"},
        {
            "role": "assistant",
            "content": "Oi! Tudo bem 😊 E com você? Como posso te ajudar?",
        },
        {
            "role": "user",
            "content": (
                "gostaria de me informar sobre valores e saber como funciona "
                "o upgrade do aparelho antigo"
            ),
        },
    ]
    text = "meu aparelho atual é um 14 pro com 76% de bateria e 128GB"

    decision = await service.respond(text, history=history)

    assert is_trade_in_context_request(text, history) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []

    catalog_question = "Quanto custa o iPhone 14 Pro de 128 GB?"
    catalog_decision = await service.respond(catalog_question, history=history)
    assert is_trade_in_context_request(catalog_question, history) is False
    assert catalog_decision.reply != TRADE_IN_FORM

    repair_question = (
        "Meu aparelho atual é um 14 Pro com 76% de bateria e 128 GB; "
        "preciso trocar só a bateria."
    )
    repair_decision = await service.respond(repair_question, history=history)
    assert is_trade_in_context_request(repair_question, history) is False
    assert repair_decision.reply != TRADE_IN_FORM

    parts_question = "Vocês compram só a bateria do iPhone 14 Pro?"
    parts_decision = await service.respond(parts_question, history=history)
    assert is_trade_in_context_request(parts_question, history) is False
    assert parts_decision.reply == PARTS_BUYBACK_REPLY


@pytest.mark.asyncio
async def test_complete_bare_iphone_profile_sends_evaluation_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "eu tenho um 16 plus rosa, bateria 93%, funciona tudo, tem caixa"
    history = [
        {"role": "user", "content": "oii bom dia, tudo bem?"},
        {
            "role": "assistant",
            "content": "Cwb.iphones agradece seu contato. Como podemos ajudar?",
        },
    ]

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_age_and_catalog_model_do_not_combine_into_owned_iphone_profile(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "Tenho 16 anos. Quanto custa um 16 Plus em perfeito estado?"

    decision = await service.respond(text)

    assert is_trade_in_request(text) is False
    assert decision.handoff is False
    assert decision.reply != TRADE_IN_FORM


@pytest.mark.asyncio
async def test_customer_going_to_store_to_buy_does_not_receive_trade_in_form(tmp_path):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Vocês tem loja física??"},
        {
            "role": "assistant",
            "content": (
                "Sim, temos loja física. Hoje é sexta-feira, 09/10/2026. "
                "Atendemos hoje das 09:00 às 18:00, com horário marcado. "
                "Endereço: Avenida Nossa Senhora da Luz, 1341 - Jardim Social, "
                "Curitiba - PR, 82520-060. Posso marcar uma visita para hoje? "
                "Qual horário fica melhor para você?"
            ),
        },
        {"role": "user", "content": "Pode me mandar fotos do celular??"},
        {"role": "user", "content": "Pq aí vou na loja comprar já"},
    ]
    text = "Preciso de um cell até terça feira 😬"

    decision = await service.respond(text, history=history)
    model_trade_in_candidate = _ensure_trade_in_form_before_handoff(
        AgentDecision(
            reply=TRADE_IN_FORM,
            handoff=True,
            handoff_reason=TRADE_IN_REASON,
            product_references=["iphone-13-128"],
            image_urls=["https://example.test/iphone-13.jpg"],
        ),
        text,
        history,
    )
    explicit_buyback_text = "Vocês compram iPhone 13? Vou na loja comprar outro."
    explicit_buyback_decision = await service.respond(explicit_buyback_text)

    recent_user_context = " ".join(
        item["content"] for item in history if item["role"] == "user"
    )
    assert is_trade_in_request(recent_user_context) is False
    assert decision.reply == PURCHASE_WITHOUT_TRADE_IN_REPLY
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert model_trade_in_candidate.reply == PURCHASE_WITHOUT_TRADE_IN_REPLY
    assert model_trade_in_candidate.handoff is False
    assert model_trade_in_candidate.product_references == []
    assert model_trade_in_candidate.image_urls == []
    assert is_trade_in_request(explicit_buyback_text) is True
    assert explicit_buyback_decision.reply == TRADE_IN_FORM
    assert explicit_buyback_decision.handoff is False


@pytest.mark.parametrize("form_already_sent", [False, True])
def test_trade_in_photo_fallback_sends_available_form_once(form_already_sent):
    history = [
        {"role": "user", "content": "Quero dar meu iPhone 13 na troca pelo iPhone 16."},
        {"role": "assistant", "content": "Temos iPhone 16 lacrado por encomenda."},
    ]
    if form_already_sent:
        history.append({"role": "assistant", "content": TRADE_IN_FORM})
    model_decision = AgentDecision(
        reply=(
            "Pela imagem, é um iPhone 13 de 128 GB com bateria em 77%. "
            "Para avaliarmos na troca, precisamos do formulário de avaliação. "
            "Não tenho o formulário disponível aqui. Pode me enviar?"
        ),
        handoff=False,
    )

    decision = _ensure_trade_in_form_before_handoff(
        model_decision,
        "Está funcionando normalmente e nunca foi aberto.",
        history,
        image_description="Captura dos ajustes do iPhone 13 de 128 GB, bateria em 77%.",
    )

    expected_reply = (
        "Pode preencher a lista de avaliação que enviei aqui na conversa?"
        if form_already_sent
        else TRADE_IN_FORM
    )
    assert decision.reply == expected_reply
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_catalog_purchase_today_question_with_typo_does_not_send_evaluation_form(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Teria o iPhone 16e?"},
        {
            "role": "assistant",
            "content": (
                "Encontrei estas opções de iPhone 16e: seminovo por R$ 2.810 "
                "e lacrado por R$ 3.100."
            ),
        },
        {"role": "user", "content": "Eu tinha visto um de R$ 1.600 com bateria 97%."},
        {
            "role": "assistant",
            "content": "O iPhone 16e seminovo disponível está por R$ 2.810, com bateria em 100%.",
        },
        {"role": "user", "content": "Me dá mais detalhes desse iPhone 16e de 2.800."},
        {
            "role": "assistant",
            "content": "É um iPhone 16e seminovo, preto, com 128GB e bateria em 100%.",
        },
        {"role": "user", "content": "Que horas abre a loja?"},
        {
            "role": "assistant",
            "content": "A loja abre de segunda a sexta, às 9h, até as 18h.",
        },
    ]
    text = "Não teria como eu compra esse iPhone hoje? Ou só segundo mesmo"

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is False
    assert "lista de avaliação" not in decision.reply.lower()
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_owned_iphone_quote_followed_by_base_de_troca_sends_evaluation_form(
    tmp_path,
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    quote = "Queria cotar o meu iPhone c vc"
    history = [{"role": "user", "content": quote}]

    quote_decision = await service.respond(quote)
    decision = await service.respond("A base de troca", history=history)

    assert is_trade_in_request(quote) is True
    assert quote_decision.reply == TRADE_IN_FORM
    assert quote_decision.handoff is False
    assert is_trade_in_context_request("A base de troca", history) is True
    assert is_parts_buyback_request("A base de troca") is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []

    catalog_quote = "Queria cotar o iPhone 16."
    catalog_quote_decision = await service.respond(catalog_quote)
    assert is_trade_in_request(catalog_quote) is False
    assert catalog_quote_decision.reply != TRADE_IN_FORM
    assert catalog_quote_decision.handoff is False

    catalog_question = "Quanto custa o iPhone 17 Pro Max?"
    catalog_decision = await service.respond(catalog_question, history=history)
    assert is_trade_in_context_request(catalog_question, history) is False
    assert catalog_decision.reply != TRADE_IN_FORM
    assert catalog_decision.handoff is False

    purchase_question = "Quero comprar o iPhone 17 Pro Max."
    purchase_decision = await service.respond(purchase_question, history=history)
    assert is_trade_in_context_request(purchase_question, history) is False
    assert purchase_decision.reply != TRADE_IN_FORM
    assert purchase_decision.handoff is False

    repair_question = "Preciso trocar só a bateria do meu iPhone."
    repair_decision = await service.respond(repair_question, history=history)
    assert is_trade_in_context_request(repair_question, history) is False
    assert repair_decision.reply != TRADE_IN_FORM

    parts_question = "Vocês compram só a bateria do iPhone 13?"
    parts_decision = await service.respond(parts_question, history=history)
    assert is_trade_in_context_request(parts_question, history) is False
    assert parts_decision.reply == PARTS_BUYBACK_REPLY


@pytest.mark.asyncio
async def test_17e_exchange_lists_requested_seminovos_and_sends_full_evaluation_form(
    tmp_path,
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(
        _env_file=None,
        openai_api_key=None,
        google_sheets_enabled=False,
        mercado_cache_ttl_seconds=60,
        faq_path=str(tmp_path / "faq.yaml"),
    )
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-17-semi",
            name="iPhone 17",
            category="Celular",
            capacity="128 GB",
            color="Preto",
            source="mercado_phone",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=4200,
            battery_health=90,
            search_text="iPhone 17 128 GB Preto seminovo bateria 90% em estoque",
        ),
        InventoryItem(
            external_id="iphone-17-pro-semi",
            name="iPhone 17 Pro",
            category="Celular",
            capacity="256 GB",
            color="Prateado",
            source="mercado_phone",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=5200,
            battery_health=91,
            search_text="iPhone 17 Pro 256 GB Prateado seminovo bateria 91% em estoque",
        ),
        InventoryItem(
            external_id="iphone-17-pro-sealed",
            name="iPhone 17 Pro",
            category="Celular",
            capacity="256 GB",
            color="Azul-intenso",
            source="mercado_phone",
            condition="NOVO LACRADO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=6900,
            search_text="iPhone 17 Pro 256 GB Azul-intenso novo lacrado em estoque",
        ),
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    initial_message = (
        "Boa tarde, tenho um 17e e estava procurando um semi 17/17pro para troca, "
        "o meu foi comprado novo em junho"
    )

    catalog_decision = await service.respond(initial_message)

    assert catalog_decision.handoff is False
    assert catalog_decision.reply != TRADE_IN_FORM
    assert is_trade_in_request(initial_message) is False
    assert is_parts_buyback_request(initial_message) is False
    assert set(catalog_decision.product_references) == {
        "iphone-17-semi",
        "iphone-17-pro-semi",
    }
    assert "iPhone 17" in catalog_decision.reply
    assert "iPhone 17 Pro" in catalog_decision.reply
    assert "SEMINOVO" in catalog_decision.reply
    assert "NOVO LACRADO" not in catalog_decision.reply

    history = [
        {"role": "user", "content": initial_message},
        {"role": "assistant", "content": catalog_decision.reply},
    ]
    followup = "semi não tem? não queria dar uma volta tão alta"
    evaluation_decision = await service.respond(followup, history=history)

    assert is_trade_in_context_request(followup, history) is True
    assert evaluation_decision.reply == TRADE_IN_FORM
    assert evaluation_decision.handoff is False
    assert evaluation_decision.product_references == []
    assert evaluation_decision.image_urls == []
    assert "Qual modelo de iPhone?" in evaluation_decision.reply
    assert "Qual a % da Saúde da bateria?" in evaluation_decision.reply
    assert "avaliação prévia" in evaluation_decision.reply

    buyer_history = [
        {"role": "user", "content": "Quero comprar um iPhone 17 Pro seminovo"},
        {"role": "assistant", "content": "Encontrei opções seminovas de iPhone 17 Pro."},
    ]
    assert is_trade_in_context_request(followup, buyer_history) is False

    repair_decision = await service.respond(
        "Quero trocar somente a bateria",
        history=history,
    )
    assert is_trade_in_context_request("Quero trocar somente a bateria", history) is False
    assert repair_decision.reply != TRADE_IN_FORM

    parts_decision = await service.respond(
        "Vocês compram só a bateria do iPhone 17e?",
        history=history,
    )
    assert is_parts_buyback_request("Vocês compram só a bateria do iPhone 17e?") is True
    assert parts_decision.reply == PARTS_BUYBACK_REPLY


@pytest.mark.asyncio
async def test_complete_owned_iphone_buyback_after_selecting_catalog_phone_sends_form(
    tmp_path,
):
    class EmptyMercadoClient:
        async def fetch_all_inventory(self):
            return []

    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(
            EmptyMercadoClient(), settings, cache_path=tmp_path / "inventory.json"
        ),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "assistant",
            "content": (
                "Opções de iPhone 16 Pro Max seminovos:\n"
                "• Titânio deserto — 256 GB — R$ 5.170,00 | bateria 89%\n"
                "• Titânio preto — 256 GB — R$ 5.280,00 | bateria 89%\n"
                "• Titânio natural — 512 GB — R$ 5.510,00 | bateria 91%"
            ),
        },
        {"role": "assistant", "content": "Qual você prefere?"},
        {"role": "user", "content": "o primeiro"},
        {
            "role": "assistant",
            "content": (
                "Perfeito 😊 O primeiro é o iPhone 16 Pro Max seminovo, "
                "titânio deserto, 256GB, bateria em 89%, por R$ 5.170,00. "
                "Quer enviar as fotos ou fazer uma simulação de parcelas?"
            ),
        },
    ]
    text = (
        "eu tenho um 14 pro max preto com 85 de bateria nunca foi aberto "
        "vcs pegam quando nele?"
    )

    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []
    assert is_parts_buyback_request(text) is False
    assert is_trade_in_request(text) is True


@pytest.mark.asyncio
async def test_owned_iphone_with_broken_camera_and_upgrade_offer_sends_evaluation_form(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "[vídeo do aparelho]"},
        {
            "role": "assistant",
            "content": "Oi! 😊 Não recebi o conteúdo da sua mensagem. Como posso ajudar?",
        },
    ]
    text = (
        "Boa tarde, tenho este 12 pro max saúde 76% 128GB com a câmera do zoom "
        "quebrada como aparece no vídeo, gostaria de saber quanto vocês pegam "
        "nele para eu fazer um upgrade com vocês"
    )

    decision = await service.respond(text, history=history)

    assert is_parts_buyback_request(text) is False
    assert is_trade_in_request(text) is True
    assert is_trade_in_context_request(text, history) is True
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []

    buyer_text = "Quero comprar um iPhone 12 Pro Max 128GB lacrado."
    buyer_decision = await service.respond(buyer_text)
    assert is_trade_in_request(buyer_text) is False
    assert buyer_decision.reply != TRADE_IN_FORM
    assert buyer_decision.handoff is False

    repair_text = "Tenho um iPhone 12 Pro Max com a câmera quebrada. Vocês consertam?"
    repair_decision = await service.respond(repair_text)
    assert is_trade_in_request(repair_text) is False
    assert repair_decision.reply != TRADE_IN_FORM

    parts_text = "Vocês compram só a câmera do iPhone 12 Pro Max?"
    parts_decision = await service.respond(parts_text)
    assert is_parts_buyback_request(parts_text) is True
    assert parts_decision.reply == PARTS_BUYBACK_REPLY
    assert parts_decision.handoff is False


@pytest.mark.asyncio
async def test_owned_iphone_profile_selling_only_battery_stays_in_parts_flow(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "eu tenho um 14 pro max preto com 85 de bateria, "
        "vcs compram só a bateria dele?"
    )

    decision = await service.respond(text)

    assert is_parts_buyback_request(text) is True
    assert is_trade_in_request(text) is False
    assert decision.reply == PARTS_BUYBACK_REPLY
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_owned_iphone_description_then_trade_in_followup_sends_evaluation_form(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    device_message = (
        "Então estou com 1 aparelho\n"
        "iPhone 14. Pro Max cor roxa sem risco sem trincado peças originais"
    )

    condition_decision = await service.respond(device_message)
    assert condition_decision.reply == CONDITION_HANDOFF_REPLY

    history = [
        {"role": "user", "content": device_message},
        {"role": "assistant", "content": condition_decision.reply},
        {"role": "user", "content": "Pretendo trocar de aparelho"},
    ]
    followup = "Vocês pegam como parte"

    decision = await service.respond(followup, history=history)

    assert is_trade_in_context_request(followup, history) is True
    assert is_parts_buyback_request(followup) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []

    parts_question = "Vocês compram só a bateria do iPhone 14 Pro Max?"
    parts_decision = await service.respond(parts_question, history=history)
    assert is_parts_buyback_request(parts_question) is True
    assert parts_decision.reply == PARTS_BUYBACK_REPLY
    assert parts_decision.handoff is False

    repair_question = "Quero trocar somente a bateria"
    repair_decision = await service.respond(repair_question, history=history)
    assert is_trade_in_context_request(repair_question, history) is False
    assert repair_decision.reply != TRADE_IN_FORM

    buyer_history = [
        {"role": "user", "content": "Quero comprar um iPhone 14 Pro Max"},
        {
            "role": "assistant",
            "content": "Encontrei opções de iPhone 14 Pro Max no catálogo.",
        },
    ]
    buyer_decision = await service.respond(followup, history=buyer_history)
    assert is_trade_in_context_request(followup, buyer_history) is False
    assert buyer_decision.reply != TRADE_IN_FORM
    assert buyer_decision.handoff is False


@pytest.mark.asyncio
async def test_owned_iphones_offered_after_catalog_budget_question_send_evaluation_form(
    tmp_path,
):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {
            "role": "assistant",
            "content": (
                "No momento, só encontrei o iPhone 17 Pro Max seminovo de 512GB "
                "por R$ 7.400,00, com bateria em 100%. Não apareceu uma opção "
                "com menos GB disponível."
            ),
        },
        {"role": "user", "content": "Entendi"},
        {
            "role": "user",
            "content": "É pq tenho uma proposta mas não vale tudo isso",
        },
        {
            "role": "assistant",
            "content": (
                "Entendo 😊 No momento, esse é o único iPhone 17 Pro Max seminovo "
                "disponível. Se quiser, posso procurar outros modelos seminovos "
                "numa faixa de preço mais acessível. Qual valor você tinha em mente?"
            ),
        },
    ]
    text = "Queria dar meus iPhones 12 de 128gb e um 14 pro de 256gb"

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []

    buyer_history = [
        {"role": "user", "content": "Quero comprar um iPhone 17 Pro Max"},
        {
            "role": "assistant",
            "content": (
                "Encontrei o iPhone 17 Pro Max seminovo por R$ 7.400,00. "
                "Quer saber mais?"
            ),
        },
    ]
    assert is_trade_in_context_request(text, buyer_history) is False


@pytest.mark.asyncio
async def test_owned_iphone_details_after_catalog_trade_question_send_evaluation_form(
    tmp_path,
):
    settings = Settings(
        _env_file=None,
        openai_api_key=None,
        google_sheets_enabled=False,
        faq_path=str(tmp_path / "faq.yaml"),
    )
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Opa boa tarde"},
        {"role": "user", "content": "Tudo certo"},
        {
            "role": "assistant",
            "content": "Opa, boa tarde! Tudo certo por aqui. Como posso te ajudar?",
        },
        {
            "role": "user",
            "content": "Vocês tem 14 pro ou pro Max 256 ou 15 pro ou pro Max ?",
        },
        {"role": "user", "content": "E qual valores e se pega troca ?"},
        {
            "role": "assistant",
            "content": (
                "Sim 😊 Encontrei estas opções de IPHONE 14 PRO disponíveis: "
                "IPHONE 14 PRO — PRETO ESPACIAL — 256GB — SEMINOVO — "
                "R$ 3.080,00 | Bat: 84%"
            ),
        },
    ]
    text = "Tenho um 16 128 todo original com caixa bateria 87 %"

    decision = await service.respond(text, history=history)

    assert is_trade_in_request(text) is False
    assert is_trade_in_context_request(text, history) is True
    assert is_parts_buyback_request(text) is False
    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []

    buyer_history = [
        {"role": "user", "content": "Quero comprar um iPhone 14 Pro Max"},
        {
            "role": "assistant",
            "content": "Encontrei opções de iPhone 14 Pro Max no catálogo.",
        },
    ]
    buyer_decision = await service.respond(text, history=buyer_history)
    assert is_trade_in_context_request(text, buyer_history) is False
    assert buyer_decision.reply != TRADE_IN_FORM
    assert buyer_decision.handoff is False

    parts_question = "Vocês compram só a bateria do iPhone 16?"
    parts_decision = await service.respond(parts_question, history=history)
    assert is_parts_buyback_request(parts_question) is True
    assert parts_decision.reply == PARTS_BUYBACK_REPLY
    assert parts_decision.handoff is False

    repair_question = "Tenho um 16 128 com bateria 87 %, quero trocar somente a bateria"
    repair_decision = await service.respond(repair_question, history=history)
    assert is_trade_in_context_request(repair_question, history) is False
    assert repair_decision.reply != TRADE_IN_FORM

    repair_history = [
        {"role": "user", "content": "Quero comprar um iPhone 14 Pro Max"},
        {
            "role": "assistant",
            "content": "Encontrei opções de iPhone 14 Pro Max no catálogo.",
        },
        {
            "role": "user",
            "content": "Vocês aceitam aparelho para troca de bateria?",
        },
    ]
    owned_profile_after_repair_question = "Tenho um 16 128 com bateria 87 %"
    repair_context_decision = await service.respond(
        owned_profile_after_repair_question,
        history=repair_history,
    )
    assert (
        is_trade_in_context_request(
            owned_profile_after_repair_question,
            repair_history,
        )
        is False
    )
    assert repair_context_decision.reply != TRADE_IN_FORM

    replacement_history = [
        {"role": "user", "content": "Quero comprar um iPhone 14 Pro Max"},
        {
            "role": "assistant",
            "content": "Encontrei opções de iPhone 14 Pro Max no catálogo.",
        },
        {
            "role": "user",
            "content": "Vocês aceitam aparelho com troca de bateria como entrada?",
        },
    ]
    replacement_profile = "Tenho um 16 128 com bateria 87 %"
    replacement_decision = await service.respond(
        replacement_profile,
        history=replacement_history,
    )
    assert is_trade_in_context_request(replacement_profile, replacement_history) is True
    assert replacement_decision.reply == TRADE_IN_FORM
    assert replacement_decision.handoff is False


@pytest.mark.asyncio
async def test_iphone_entry_offer_after_catalog_photos_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, google_sheets_enabled=False)
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = "eutenho um iphone 14 para dar de entrada como funcionaria?"
    history = [
        {
            "role": "user",
            "content": "Queria ver os valores dos IPhone 16 pro max Por gentileza",
        },
        {
            "role": "assistant",
            "content": "Encontrei opções de iPhone 16 Pro Max seminovo.",
        },
        {"role": "user", "content": "Só trabalha com semi novos?"},
        {
            "role": "assistant",
            "content": "Sim, encontrei estas opções seminovas disponíveis.",
        },
        {
            "role": "user",
            "content": "Tem fotos desse titanio deserto de 256gb?",
        },
        {
            "role": "assistant",
            "content": "Claro! Seguem as fotos do IPHONE 16 PRO MAX 256GB.",
        },
        *[
            {"role": "assistant", "content": "imagem ocultada"}
            for _ in range(7)
        ],
    ]

    assert is_trade_in_request(text) is True
    decision = await service.respond(text, history=history)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
    assert decision.product_references == []
    assert decision.image_urls == []


@pytest.mark.asyncio
async def test_only_seminovos_question_explains_new_sealed_order_option(tmp_path):
    settings = Settings(openai_api_key=None, google_sheets_enabled=False)
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    history = [
        {"role": "user", "content": "Queria ver os valores dos iPhones 16 Pro Max"},
        {
            "role": "assistant",
            "content": "Encontrei opções de iPhone 16 Pro Max seminovo.",
        },
    ]

    decision = await service.respond("Só trabalha com semi novos?", history=history)

    assert decision.reply == FAQStore(settings.faq_file).get("condicao")
    assert "lacrados" in decision.reply.lower()
    assert decision.handoff is False


@pytest.mark.asyncio
async def test_store_condition_question_does_not_override_iphone_sale_offer(tmp_path):
    settings = Settings(openai_api_key=None, google_sheets_enabled=False)
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )

    decision = await service.respond("Só quero vender meu iPhone 14 seminovo")

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False
def test_payment_question_preserves_following_explicit_trade_in():
    assert is_trade_in_request(
        "Qual forma de pagamento vcs aceitam?\nVocês aceitam meu iPhone 13 na troca?"
    )


@pytest.mark.asyncio
async def test_owned_iphone_credit_toward_installments_sends_evaluation_form(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = InventoryCache(None, settings, cache_path=tmp_path / "inventory.json")
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    request = (
        "Boa tarde.\nGostaria de uma informação com vocês.\n"
        "Tenho um iPhone 15 / bateria 86%, totalmente original e sem nenhuma "
        "substituição de tela e etc.\nquanto valeria pra vocês e quanto ele abateria "
        "no valor do IPhone 18 Pro Max 256gb ?\nNas parcelas no caso.\n"
        "Não sei se expliquei bem\nKkk"
    )

    decision = await agent.respond(request)

    assert decision.reply == TRADE_IN_FORM
    assert decision.handoff is False

    clarification = await agent.respond(
        "Não, seria dar meu iPhone como parte do pagamento.",
        history=[{"role": "user", "content": request}],
    )

    assert clarification.reply == TRADE_IN_FORM
    assert clarification.handoff is False


@pytest.mark.asyncio
@pytest.mark.parametrize("available", [(256,), (512,), (256, 512), ()])
async def test_stock_before_trade_offer(tmp_path, available):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    cache = StoreCatalogCache(object(), settings, cache_path=tmp_path / "inventory.json")
    cache.items = [
        InventoryItem(
            external_id=f"{model}-{capacity}",
            name=f"iPhone {model}",
            category="Celular",
            capacity=f"{capacity} GB",
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3990,
            source="mercado_phone",
            search_text=f"iphone {model.lower()} {capacity} gb seminovo",
        )
        for model, capacity in [
            ("13 Pro", 128), ("14", 256), ("15 Pro", 128),
            *(("15 Pro", size) for size in available),
        ]
    ]
    cache.last_refresh = time.time()
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    text = (
        "Vocês tem 15 PRO 256gb? e 512gb? Tenho um 13 PRO 128gb e um 14 256gb "
        "pra troca, pra mim e pra minha esposa"
    )
    decision = await service.respond(text)
    assert "iPhone 15 Pro" in decision.reply
    for size in available:
        assert f"{size} GB" in decision.reply
    assert decision.reply.count(TRADE_IN_FORM) == 1
    assert not decision.handoff
    assert set(decision.product_references) == {f"15 Pro-{size}" for size in available}
    assert "Lista completa" not in decision.reply


@pytest.mark.parametrize("suffix", ["para vender", "sem troca", "pra troca de bateria"])
def test_stock_before_trade_requires_device_exchange(suffix):
    text = f"Tem 15 Pro 256gb? Tenho um 13 Pro 128gb {suffix}"
    assert trade_in_catalog_target(text) is None


@pytest.mark.asyncio
async def test_owned_phone_difference_with_accessories(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file),
        settings,
        offline=True,
    )
    text = (
        "Bom dia! To com um iPhone branco 16, 92% de bateria, acompanha caixa "
        "e carregador original. Quanto eu teria que dar de volta pro 17 pro?"
    )
    decision = await service.respond(text, history=[])
    assert TRADE_IN_FORM in decision.reply
    assert "capinha" not in decision.reply
    assert not decision.handoff
    assert not decision.product_references
    assert not decision.image_urls
    assert trade_in_catalog_target(text).rstrip("?").strip() == "iPhone 17 pro"

    accessories = await service.respond(
        "Na compra de um iPhone, acompanha alguma coisa? Como capa, película e carregador?",
        history=[],
    )
    assert "cabo" in accessories.reply.lower()
    assert TRADE_IN_FORM not in accessories.reply

@pytest.mark.asyncio
async def test_buyback_inverted_price_after_upgrade_question(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file), settings, offline=True,
    )
    first = "Ola. Queria ver se vcs apegam iPhone na compra de um\nNovo"
    second = "e vocês pagam quanto no 15 128gb saude da bateria 79%"
    history = [{"role": "assistant", "content": "Como podemos ajudar?"}]
    for message, context in [
        (second, []),
        (first, history),
        (second, history + [
            {"role": "user", "content": first},
            {"role": "assistant", "content": "📋 Lista completa de produtos disponíveis: iPhone 16"},
        ]),
        (second, history + [
            {"role": "user", "content": first},
            {"role": "assistant", "content": TRADE_IN_FORM},
        ]),
        (first + "\n" + second, history),
    ]:
        decision = await service.respond(message, history=context)
        assert decision.reply == TRADE_IN_FORM, message
        assert not decision.handoff
        assert not decision.product_references and not decision.image_urls


def test_buyback_price_excludes_purchase_and_parts():
    assert is_trade_in_request("Vcs pagam quanto no 14 Pro 256 GB?")
    assert not is_trade_in_request("Quanto pago no 15 128GB novo?")
    assert not is_trade_in_request("Vocês pagam quanto na bateria do iPhone 15?")

@pytest.mark.asyncio
async def test_owned_phone_sale_after_greetings_and_catalog_misroute(tmp_path):
    settings = Settings(openai_api_key=None, faq_path=str(tmp_path / "faq.yaml"))
    service = AgentService(
        InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json"),
        FAQStore(settings.faq_file), settings, offline=True,
    )
    history = [
        {"role": "user", "content": "Opa"},
        {"role": "assistant", "content": "Opa! Tudo bem? Como podemos ajudar?"},
        {"role": "user", "content": "Opa\nBoa tarde"},
        {"role": "assistant", "content": "Opa! Boa tarde 😊 Como posso te ajudar?"},
    ]
    first = "Tenho um 16e pra vende"
    for message in (first, "Eu tenho um 16e pra vende"):
        decision = await service.respond(message, history=history)
        assert decision.reply == TRADE_IN_FORM
        assert not decision.handoff
        assert not decision.product_references and not decision.image_urls
        history.extend([
            {"role": "user", "content": first},
            {"role": "assistant", "content": "📋 Lista completa de produtos disponíveis:\n"
             "📱 Seminovos disponíveis para venda:\nIPHONE 15 PRO"},
        ])


def test_owned_phone_sale_requires_ownership_and_device():
    assert is_trade_in_request("Tenho um 16e pra vender")
    assert is_trade_in_request("Possuo um 15 Pro Max 256GB para vender")
    assert is_trade_in_request("Tenho um celular pra vende")
    assert not is_trade_in_request("Vocês têm um 16e pra vende?")
    assert not is_trade_in_request("Tenho uma capa de 16e pra vende")
    assert not is_trade_in_request("Tenho 16 anos pra vender")
    assert not is_trade_in_request("Tenho um celular pra vende, é um Motorola")
    assert not is_trade_in_request("Não tenho um 16e pra vende, só quero comprar")

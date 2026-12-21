from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from app.adapters.catalog_cache import StoreCatalogCache
from app.adapters.mercado_phone import InventoryCache
from app.agent import (
    AgentService,
    _should_use_early_photo_installment_interpreter,
    _should_use_turn_interpreter,
)
from app.config import Settings
from app.faq import FAQStore
from app.schemas import AgentDecision, InventoryItem, TurnInterpretation
from app.trade_in import TRADE_IN_FORM


def test_interpreter_targets_ambiguous_multi_model_messages():
    assert _should_use_turn_interpreter(
        "Não\nEu queria ou o 14 ou o 15\nTalvez até o fim do ano o 16",
        history=None,
    )


def test_interpreter_skips_simple_catalog_and_trade_in_requests():
    assert not _should_use_turn_interpreter("Tem iPhone 14?", history=None)
    assert not _should_use_turn_interpreter(
        "Quero dar meu iPhone 13 como entrada",
        history=None,
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Me manda fotos do iPhone 15 128 GB e simula em 12x", True),
        ("Me manda fotos do iPhone 15 128 GB", False),
        ("Me manda fotos do iPhone 15 128 GB. Tem juros?", False),
    ],
)
def test_early_interpreter_targets_only_photo_and_installment_simulation_turns(text, expected):
    assert _should_use_early_photo_installment_interpreter(text, history=None) is expected


def _agent_service(tmp_path) -> AgentService:
    settings = Settings(
        openai_api_key="test-key",
        faq_path=str(tmp_path / "faq.yaml"),
    )
    cache = InventoryCache(object(), settings, cache_path=tmp_path / "inventory.json")
    service = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    service.offline = False
    service.agent = object()
    service.turn_interpreter = object()
    return service


@pytest.mark.asyncio
async def test_photo_and_installment_turn_uses_interpreter_before_photo_handler(tmp_path, monkeypatch):
    service = _agent_service(tmp_path)
    interpretation = TurnInterpretation(
        intents=["photos", "installments"],
        current_request="Enviar fotos e simular o parcelamento do iPhone 15 128 GB",
        confidence="high",
    )
    calls: list[str] = []

    async def interpret(*args, **kwargs):
        calls.append("interpret")
        return interpretation

    async def respond_with_customer_agent(text, history, image_description=None, interpretation=None):
        calls.append("customer_agent")
        assert interpretation is not None
        return AgentDecision(
            reply="Seguem as fotos e a simulação do parcelamento.",
            confidence="high",
        )

    async def unexpected_photo_handler(*args, **kwargs):
        pytest.fail("O agente semântico deve receber as duas intenções antes do atalho de fotos")

    monkeypatch.setattr(service, "_interpret_turn", interpret)
    monkeypatch.setattr(service, "_run_customer_agent", respond_with_customer_agent)
    monkeypatch.setattr(service, "_try_product_photos", unexpected_photo_handler)

    decision = await service.respond(
        "Me manda fotos do iPhone 15 128 GB e simula em 12x"
    )

    assert decision.reply == "Seguem as fotos e a simulação do parcelamento."
    assert calls == ["interpret", "customer_agent"]


@pytest.mark.asyncio
async def test_ambiguous_turn_interpretation_is_passed_to_customer_agent(tmp_path, monkeypatch):
    service = _agent_service(tmp_path)
    interpretation = TurnInterpretation(
        intents=["catalog"],
        current_request="Consultar iPhone 14 ou 15 agora",
        future_or_hypothetical_interest=["iPhone 16 perto do fim do ano"],
        rejected_suggestions=["outra opção sugerida anteriormente"],
        confidence="high",
    )
    calls: list[tuple[str, TurnInterpretation | None]] = []

    async def interpret(*args, **kwargs):
        return interpretation

    async def respond_with_customer_agent(text, history, image_description=None, interpretation=None):
        calls.append((text, interpretation))
        return AgentDecision(
            reply="Vou consultar as opções atuais e separar o modelo futuro como possibilidade.",
            confidence="high",
            product_references=["iphone-14-128"],
        )

    monkeypatch.setattr(service, "_interpret_turn", interpret)
    monkeypatch.setattr(service, "_run_customer_agent", respond_with_customer_agent)

    decision = await service.respond(
        "Não\nEu queria ou o 14 ou o 15\nTalvez até o fim do ano o 16"
    )

    assert decision.reply.startswith("Vou consultar as opções atuais")
    assert decision.product_references == ["iphone-14-128"]
    assert calls == [
        (
            "Não\nEu queria ou o 14 ou o 15\nTalvez até o fim do ano o 16",
            interpretation,
        )
    ]


@pytest.mark.asyncio
async def test_model_runs_record_sdk_usage_for_interpreter_and_customer_agent(tmp_path, monkeypatch):
    service = _agent_service(tmp_path)
    events = []
    service.usage_recorder = lambda **event: events.append(event)
    usage = SimpleNamespace(
        requests=2,
        input_tokens=10,
        output_tokens=4,
        total_tokens=14,
        input_tokens_details=SimpleNamespace(cached_tokens=3),
        output_tokens_details=SimpleNamespace(reasoning_tokens=2),
    )
    interpretation = TurnInterpretation(intents=["catalog"], confidence="high")
    decision = AgentDecision(reply="Vou consultar o catálogo.", confidence="high")

    async def runner_run(agent, _prompt, **_kwargs):
        output = interpretation if agent is service.turn_interpreter else decision
        return SimpleNamespace(
            final_output=output,
            context_wrapper=SimpleNamespace(usage=usage),
        )

    monkeypatch.setattr("app.agent.Runner.run", runner_run)

    assert await service._interpret_turn("Tem iPhone 15?", history=None) == interpretation
    assert await service._run_customer_agent("Tem iPhone 15?", history=None) == decision

    assert [event["stage"] for event in events] == ["turn_interpreter", "customer_agent"]
    assert all(event["requests"] == 2 for event in events)
    assert all(event["input_tokens"] == 10 for event in events)
    assert all(event["output_tokens"] == 4 for event in events)
    assert all(event["total_tokens"] == 14 for event in events)
    assert all(event["cached_input_tokens"] == 3 for event in events)
    assert all(event["reasoning_tokens"] == 2 for event in events)
    assert all(event["status"] == "success" for event in events)


@pytest.mark.asyncio
async def test_ambiguous_turn_can_request_clarification_without_customer_agent(
    tmp_path,
    monkeypatch,
):
    service = _agent_service(tmp_path)
    interpretation = TurnInterpretation(
        intents=["catalog", "installments"],
        needs_clarification=True,
        clarification_question="Você quer comparar os modelos ou consultar parcelas de algum deles?",
        confidence="medium",
    )

    async def interpret(*args, **kwargs):
        return interpretation

    async def unexpected_customer_agent(*args, **kwargs):
        pytest.fail("O agente principal não deve responder antes do esclarecimento")

    monkeypatch.setattr(service, "_interpret_turn", interpret)
    monkeypatch.setattr(service, "_run_customer_agent", unexpected_customer_agent)

    decision = await service.respond(
        "Não\nEu queria ou o 14 ou o 15\nTalvez até o fim do ano o 16"
    )

    assert decision.reply == interpretation.clarification_question
    assert decision.handoff is False


def _stocked_agent(tmp_path, monkeypatch, interpretation):
    service = _agent_service(tmp_path)
    service.cache = StoreCatalogCache(
        object(), service.settings, cache_path=tmp_path / "inventory.json"
    )
    service.cache.items = [
        InventoryItem(
            external_id=f"15-{color.lower()}-{capacity}",
            name="iPhone 15",
            category="Celular",
            capacity=f"{capacity} GB",
            color=color,
            condition="SEMINOVO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=price,
            photo_urls=[f"https://photos.example/{color}-{capacity}.jpg"],
            search_text=f"iPhone 15 {capacity} GB {color} seminovo",
        )
        for color, capacity, price in [("Preto", 128, 3000), ("Preto", 256, 3500), ("Azul", 128, 3200)]
    ]
    service.cache.last_refresh = time.time()
    calls = []

    async def interpret(text, history, image_description=None):
        calls.append((text, history))
        return interpretation

    monkeypatch.setattr(service, "_interpret_turn", interpret)
    return service, calls


@pytest.mark.asyncio
@pytest.mark.parametrize("trade, available", [(False, True), (True, True), (True, False)])
async def test_stock_question_separates_owned_phone_from_target(tmp_path, monkeypatch, trade, available):
    model = 15 if available else 14
    message = (
        f"Se tiver o {model}, quanto vocês pegam no meu iPhone 13?" if trade
        else "Eu tenho um iPhone 13, mas agora só quero saber se tem o 15"
    )
    service, calls = _stocked_agent(tmp_path, monkeypatch, TurnInterpretation(
        intents=["catalog", "trade_in"] if trade else ["catalog"],
        catalog_product=f"iPhone {model}",
        trade_in_device="iPhone 13" if trade else None,
        trade_in_only_if_available=trade,
        confidence="high",
    ))

    decision = await service.respond(message)

    assert len(calls) == 1
    assert not decision.handoff
    assert bool(decision.product_references) == available
    assert all(ref.startswith("15-") for ref in decision.product_references)
    assert (TRADE_IN_FORM in decision.reply) == (trade and available)


@pytest.mark.asyncio
async def test_corrected_capacity_keeps_quoted_entry_and_recalculates(tmp_path, monkeypatch):
    service, calls = _stocked_agent(tmp_path, monkeypatch, TurnInterpretation(
        intents=["installments"], installment_product="iPhone 15 preto seminovo 256 GB",
        confidence="high",
    ))
    quoted = {"role": "assistant", "content": (
        "iPhone 15 preto seminovo 128 GB\nEntrada à vista: R$ 1.000,00"
    ), "whatsapp_quote": "true"}

    decision = await service.respond("Na verdade o de 256, com a mesma entrada", [quoted])

    assert len(calls) == 1 and calls[0][1][-1] == quoted
    assert "256" in decision.reply
    assert "R$ 1.000,00" in decision.reply
    assert "R$ 2.500,00" in decision.reply
    for count in range(1, 19):
        assert any(line.startswith(f"{count}x de ") for line in decision.reply.splitlines())


@pytest.mark.asyncio
@pytest.mark.parametrize("half_pix", [False, True])
async def test_grouped_photos_and_installments_use_different_colors(tmp_path, monkeypatch, half_pix):
    service, calls = _stocked_agent(tmp_path, monkeypatch, TurnInterpretation(
        intents=["photos", "installments"],
        photo_product="iPhone 15 preto seminovo 128 GB",
        installment_product="iPhone 15 azul seminovo 128 GB",
        confidence="high",
    ))
    history = [{"role": "user", "content": "Tem iPhone 15 seminovo de 128 GB?"}]

    message = "Me manda foto do preto\nE o azul quanto fica parcelado?"
    if half_pix:
        message += " Metade no Pix e metade no cartão."
    decision = await service.respond(message, history)

    assert len(calls) == 1
    assert not decision.handoff
    assert decision.product_references[0] == "15-preto-128"
    assert decision.image_urls == ["https://photos.example/Preto-128.jpg"]
    assert "R$ 3.200,00" in decision.reply
    assert ("R$ 1.600,00" in decision.reply) == half_pix
    for count in range(1, 19):
        assert any(line.startswith(f"{count}x de ") for line in decision.reply.splitlines())


@pytest.mark.asyncio
async def test_clear_stock_and_trade_requests_skip_extra_call(tmp_path, monkeypatch):
    service, calls = _stocked_agent(tmp_path, monkeypatch, None)

    stock = await service.respond("Tem iPhone 15 preto seminovo de 128 GB?")
    trade = await service.respond("Quero dar meu iPhone 13 como entrada")

    assert not calls
    assert stock.product_references == ["15-preto-128"]
    assert TRADE_IN_FORM in trade.reply


@pytest.mark.asyncio
async def test_same_entry_correction_asks_when_quote_has_no_entry(tmp_path, monkeypatch):
    service, calls = _stocked_agent(tmp_path, monkeypatch, TurnInterpretation(
        intents=["installments"], installment_product="iPhone 15 preto seminovo 256 GB",
        confidence="high",
    ))

    decision = await service.respond("Na verdade o de 256, com a mesma entrada", [
        {"role": "assistant", "content": "iPhone 15 preto seminovo 128 GB por R$ 3.000,00"},
    ])

    assert len(calls) == 1
    assert decision.reply == "Qual foi o valor da entrada que você quer manter?"


@pytest.mark.asyncio
async def test_catalog_interpretation_preserves_budget(tmp_path, monkeypatch):
    service, calls = _stocked_agent(tmp_path, monkeypatch, TurnInterpretation(
        intents=["catalog"], catalog_product="iPhone 15 seminovo", confidence="high",
    ))

    decision = await service.respond(
        "Tenho um iPhone 13, mas primeiro quero saber se tem iPhone 15 seminovo até R$ 3.000"
    )

    assert len(calls) == 1
    assert decision.product_references == ["15-preto-128"]


@pytest.mark.asyncio
@pytest.mark.parametrize("role,previous_message,keep_entry", [
    ("user", "Agora simula sem entrada", False),
    ("user", "Não quero simular sem entrada", True),
    ("assistant", "Posso simular sem entrada", True),
])
async def test_same_entry_correction_respects_newer_cancellation(
    tmp_path, monkeypatch, role, previous_message, keep_entry,
):
    service, calls = _stocked_agent(tmp_path, monkeypatch, TurnInterpretation(
        intents=["installments"], installment_product="iPhone 15 preto seminovo 256 GB",
        confidence="high",
    ))

    decision = await service.respond("Na verdade o de 256, com a mesma entrada", [
        {"role": "user", "content": "Quero dar entrada de R$ 1.000,00"},
        {"role": role, "content": previous_message},
        {"role": "assistant", "content": "iPhone 15 preto seminovo 128 GB por R$ 3.000,00"},
    ])

    assert len(calls) == 1
    assert "R$ 3.500,00" in decision.reply
    assert ("R$ 1.000,00" in decision.reply) == keep_entry
    assert any(line.startswith("18x de ") for line in decision.reply.splitlines())

@pytest.mark.asyncio
@pytest.mark.parametrize("product", ["iPhone 15 256 GB preto", "iPhone 14", "iPhone 15 128 GB preto", None])
async def test_switch_uses_only_confirmed_target(tmp_path, monkeypatch, product):
    service, calls = _stocked_agent(tmp_path, monkeypatch, TurnInterpretation(
        intents=["catalog"], catalog_product=product, confidence="high",
    ))
    decision = await service.respond("Esquece o 14, quero o 15 256 GB preto")
    assert len(calls) == 1
    if product == "iPhone 15 256 GB preto":
        assert decision.product_references == ["15-preto-256"]
        assert "3.500" in decision.reply
    else:
        assert not decision.product_references
        assert "confirmar" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("confidence", ["high", "low"])
async def test_relative_catalog_selection_refreshes_price(tmp_path, monkeypatch, confidence):
    service, calls = _stocked_agent(tmp_path, monkeypatch, TurnInterpretation(
        intents=["catalog"], catalog_product="iPhone 15 azul 128 GB seminovo", confidence=confidence,
    ))
    history = [{"role": "assistant", "content": (
        "• iPhone 15 — Preto — 256 GB — Seminovo — R$ 3.500,00\n"
        "• iPhone 15 — Azul — 128 GB — Seminovo — R$ 2.900,00"
    )}]
    decision = await service.respond("Quanto fica o segundo da lista?", history)
    assert len(calls) == 1
    assert "2.900" not in decision.reply
    if confidence == "high":
        assert decision.product_references == ["15-azul-128"]
        assert "3.200" in decision.reply
    else:
        assert not decision.product_references
        assert "confirmar" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("product,expected", [
    ("iPhone 15 256 GB preto seminovo", ["15-preto-256"]),
    ("iPhone 15 128 GB preto seminovo", []),
])
async def test_indirect_reference_requires_a_listed_variant(tmp_path, monkeypatch, product, expected):
    service, calls = _stocked_agent(tmp_path, monkeypatch, TurnInterpretation(
        intents=["catalog"], catalog_product=product, confidence="high",
    ))
    history = [{"role": "assistant", "content": (
        "• iPhone 15 — Preto — 256 GB — Seminovo — R$ 3.500,00\n"
        "• iPhone 15 — Azul — 128 GB — Seminovo — R$ 2.900,00"
    )}]
    decision = await service.respond("Quanto fica aquele que veio antes do azul?", history)
    assert len(calls) == 1
    assert decision.product_references == expected


def _planned_agent(tmp_path, monkeypatch, actions, number=2, confidence="high"):
    from app.turn_interpreter import build_turn_interpreter
    from app.offer_planner import OfferPlan

    service, _ = _stocked_agent(tmp_path, monkeypatch, None)
    service.turn_interpreter = build_turn_interpreter(service.settings)
    runs = []
    events = []
    service.usage_recorder = lambda **event: events.append(event)

    async def run(agent, prompt, **kwargs):
        runs.append((agent.model_settings.reasoning.effort, prompt))
        if actions is None:
            raise TimeoutError
        assert agent.output_type is OfferPlan
        return SimpleNamespace(final_output=OfferPlan(
            actions=actions, offer_number=number, confidence=confidence
        ))
    monkeypatch.setattr("app.agent.Runner.run", run)
    return service, runs, events


_OFFERS = {"role": "assistant", "content": (
    "• iPhone 15 — Preto — 256 GB — Seminovo — R$ 3.500,00\n"
    "• iPhone 15 — Azul — 128 GB — Seminovo — R$ 2.900,00"
)}


@pytest.mark.asyncio
async def test_plan_three_actions_one_call_and_fresh_prices(tmp_path, monkeypatch):
    service, runs, events = _planned_agent(tmp_path, monkeypatch, ["catalog", "photos", "installments"])
    result = await service.respond(
        "Esse segundo ainda tem? Manda fotos e simula com mil e meio de entrada", [_OFFERS])
    assert len(runs) == 1 and runs[0][0] == "medium"
    assert events[0]["stage"] == "offer_plan_medium"
    assert "2.900" not in runs[0][1]
    assert result.product_references == ["15-azul-128"]
    assert result.image_urls == ["https://photos.example/Azul-128.jpg"]
    assert "3.200" in result.reply and "1.700" in result.reply
    assert not result.handoff
    for n in range(1, 19):
        assert any(line.startswith(f"{n}x de ") for line in result.reply.splitlines())


@pytest.mark.asyncio
@pytest.mark.parametrize("number,confidence,actions", [
    (1, "high", ["photos"]), (99, "high", ["photos"]), (2, "low", ["photos"]),
    (2, "high", ["installments"]), (2, "high", None),
])
async def test_plan_rejects_wrong_or_failed_interpretation(tmp_path, monkeypatch, number, confidence, actions):
    service, runs, events = _planned_agent(tmp_path, monkeypatch, actions, number, confidence)
    result = await service.respond("Manda fotos do segundo", [_OFFERS])
    assert len(runs) == 1 and runs[0][0] == "low"
    assert events[0]["stage"] == "offer_plan_low"
    assert "confirmar" in result.reply
    assert not result.product_references and not result.image_urls


@pytest.mark.asyncio
async def test_offer_plan_reuses_entry_only_on_request(tmp_path, monkeypatch):
    service, runs, _ = _planned_agent(tmp_path, monkeypatch, ["installments"])
    history = [{"role": "user", "content": "Com entrada de mil e meio"}, _OFFERS]
    result = await service.respond("Simula o segundo com a mesma entrada", history)
    assert "1.500" in result.reply and "1.700" in result.reply
    cancelled = await service.respond("Simula o segundo com a mesma entrada", [
        *history, {"role": "user", "content": "Agora sem entrada"}])
    assert "Qual valor de entrada" in cancelled.reply
    separate = await service.respond("Simula o segundo com a mesma entrada", [_OFFERS])
    assert separate.reply == cancelled.reply
    assert len(runs) == 3


@pytest.mark.asyncio
async def test_offer_plan_no_stock_no_replacement(tmp_path, monkeypatch):
    service, runs, _ = _planned_agent(tmp_path, monkeypatch, ["photos"])
    service.cache.items = service.cache.items[:2]
    result = await service.respond("Manda fotos do segundo", [_OFFERS])
    assert len(runs) == 1
    assert not result.image_urls and not result.product_references


def test_buying_context_expires_and_resets():
    from app.buying_context import buying_context
    history = [{"role": "user", "content": "Quero até 4000 pronta entrega"}, _OFFERS]
    context = buying_context(history)
    assert len(context.offers) == 2 and context.ready_only and context.budget == 4000
    assert not buying_context(history + [{"role": "user", "content": "Esquece, mudei de ideia"}]).offers
    assert not buying_context(history + [{"role": "user", "content": "Tem iPhone 16?"}]).offers
    assert not buying_context(history + [{"role": "user", "content": "oi"}] * 12).offers


@pytest.mark.asyncio
@pytest.mark.parametrize("actions,has_table", [(["catalog"], False), (["installments"], True)])
async def test_plan_interprets_indirect_followup(tmp_path, monkeypatch, actions, has_table):
    service, runs, _ = _planned_agent(tmp_path, monkeypatch, actions)
    result = await service.respond("E esse azul, como fica?", [_OFFERS])
    assert len(runs) == 1
    assert result.product_references == ["15-azul-128"]
    assert ("18x de " in result.reply) is has_table
    assert not result.image_urls


@pytest.mark.asyncio
async def test_disable_offer_planning_restores_previous_path(tmp_path, monkeypatch):
    from app.offer_planner import plan_followup
    service, runs, _ = _planned_agent(tmp_path, monkeypatch, ["photos"])
    service.settings.offer_planning_enabled = False
    assert await plan_followup(service, "Manda fotos do segundo", [_OFFERS]) is None
    assert not runs


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "Não quero fotos desse segundo",
    "Esse segundo tem garantia?",
    "Aceita o meu na troca por esse segundo?",
    "Esse segundo tem entrega? Quanto custa o frete?",
    "Simula o segundo com metade no Pix",
    "Manda fotos desse e do outro",
])
async def test_specialized_or_negated_requests_bypass_offer_plan(tmp_path, monkeypatch, text):
    from app.offer_planner import plan_followup
    service, runs, _ = _planned_agent(tmp_path, monkeypatch, ["photos"])
    assert await plan_followup(service, text, [_OFFERS]) is None
    assert not runs


def test_handler_bindings_resolve():
    from app.agent_handlers import Handler
    for name, value in vars(AgentService).items():
        if isinstance(value, Handler):
            assert getattr(AgentService, name).__name__ == name


@pytest.mark.asyncio
@pytest.mark.parametrize("product", ["Apple Watch", "iPad", "MacBook", "AirPods"])
async def test_offer_plan_drops_iphone_after_family_change(tmp_path, monkeypatch, product):
    from app.offer_planner import plan_followup
    service, runs, _ = _planned_agent(tmp_path, monkeypatch, ["photos"])
    assert await plan_followup(service, f"Manda fotos desse {product}", [_OFFERS]) is None
    history = [_OFFERS, {"role": "user", "content": f"E o {product}?"},
               {"role": "assistant", "content": "Qual modelo?"}]
    assert await plan_followup(service, "Manda fotos do segundo", history) is None
    assert not runs


@pytest.mark.asyncio
async def test_cash_entry_does_not_require_catalog_action(tmp_path, monkeypatch):
    service, _, _ = _planned_agent(tmp_path, monkeypatch, ["installments"])
    result = await service.respond("Simula esse segundo com entrada de 1000 à vista", [_OFFERS])
    assert "R$ 2.200,00" in result.reply and "18x de " in result.reply


@pytest.mark.asyncio
async def test_previous_model_mention_keeps_offer_numbers(tmp_path, monkeypatch):
    service, _, _ = _planned_agent(tmp_path, monkeypatch, ["photos"])
    history = [
        {"role": "assistant", "content": (
            "• iPhone 14 — Branco — 128 GB — Seminovo — R$ 2.000,00\n"
            "• iPhone 15 — Azul — 128 GB — Seminovo — R$ 3.200,00\n"
            "• iPhone 15 — Preto — 256 GB — Seminovo — R$ 3.500,00"
        )},
        {"role": "user", "content": "Quero iPhone 15"},
        {"role": "assistant", "content": "Qual cor?"},
    ]
    result = await service.respond("Manda fotos do segundo", history)
    assert result.product_references == ["15-azul-128"]


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [True, False])
async def test_attachment_retry_checks_same_product(tmp_path, monkeypatch, approved):
    service, _, _ = _planned_agent(tmp_path, monkeypatch, ["photos"])
    original = service.cache.get
    calls = []

    async def get(reference):
        calls.append(reference)
        item = await original(reference)
        if len(calls) == 1 or not approved:
            return item.model_copy(update={"photo_urls": []})
        return item

    monkeypatch.setattr(service.cache, "get", get)
    result = await service.respond("Manda fotos do segundo", [_OFFERS])
    assert result.image_urls == (["https://photos.example/Azul-128.jpg"] if approved else [])
    assert set(calls) == {"15-azul-128"}


def test_customer_accepts_order_after_ready_only():
    from app.buying_context import buying_context
    history = [{"role": "user", "content": "Quero só pronta entrega"}]
    assert buying_context(history).ready_only
    history.append({"role": "user", "content": "Pode ser por encomenda, não precisa ser pronta entrega"})
    assert not buying_context(history).ready_only


def _service_with_plan(tmp_path, monkeypatch, output):
    from app.turn_interpreter import build_turn_interpreter
    service, _ = _stocked_agent(tmp_path, monkeypatch, None)
    service.faq = FAQStore(Settings().faq_file)
    service.turn_interpreter = build_turn_interpreter(service.settings)
    calls = []
    async def run(agent, prompt, **kwargs):
        calls.append((agent.output_type.__name__, agent.model_settings.reasoning.effort))
        return SimpleNamespace(final_output=output)
    monkeypatch.setattr("app.agent.Runner.run", run)
    return service, calls


@pytest.mark.asyncio
async def test_trade_profile_requires_customer_evidence(tmp_path, monkeypatch):
    service, calls = _service_with_plan(tmp_path, monkeypatch, {
        "answers": [{"field": field, "quote": quote} for field, quote in [
            ("model", "iPhone 13"), ("capacity", "128 GB"), ("color", "preto"),
            ("battery", "84%"), ("repairs", "nunca aberto"), ("origin", "comprei novo"),
            ("accessories", "caixa e cabo"), ("screen", "sem riscos"),
        ]], "conflicting_devices": False,
    })
    result = await service.respond(
        "iPhone 13 128 GB preto, 84% de bateria, nunca aberto, comprei novo",
        [{"role": "assistant", "content": TRADE_IN_FORM}, {"role": "user", "content": "caixa e cabo"}],
    )
    assert calls == [("Profile", "low")]
    assert "tela" in result.reply and "acessórios" not in result.reply
    assert "capacidade" not in result.reply and "bateria" not in result.reply
    assert not result.handoff and not result.product_references


@pytest.mark.asyncio
@pytest.mark.parametrize("message,topics,expected", [
    ("Vocês entregam e emitem nota fiscal?", ["delivery", "invoice"], ["Sedex", "nota fiscal"]),
    ("Como pagar e retirar?", ["payment", "pickup"], ["retirar", "crédito"]),
    ("Como agendar visita para retirada?", ["visit", "pickup"], ["retirar"]),
])
async def test_service_plan_combines_faq(tmp_path, monkeypatch, message, topics, expected):
    service, calls = _service_with_plan(tmp_path, monkeypatch, {
        "topics": topics, "needs_human": False, "uncertain": False,
    })
    decision = await service.respond(message)
    assert calls == [("PolicyPlan", "low")]
    assert all(word in decision.reply for word in expected)
    assert "agendamento confirmado" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_recommendation_filters_availability_and_budget(tmp_path, monkeypatch):
    service, calls = _service_with_plan(tmp_path, monkeypatch, {
        "priority": "battery", "objection": "none", "needs_clarification": False,
    })
    for item, battery in zip(service.cache.items, [90, 100, 96]):
        item.battery_health = battery
    service.cache.items[2].quantity = 0
    decision = await service.respond("Que iPhone você recomenda até 3300 com bateria boa?")
    assert calls == [("SalesPlan", "medium")]
    assert decision.product_references == ["15-preto-128"]
    assert "90%" in decision.reply and "3.000" in decision.reply
    assert "3.500" not in decision.reply


@pytest.mark.asyncio
async def test_sales_objection_uses_only_approved_warranty(tmp_path, monkeypatch):
    service, calls = _service_with_plan(tmp_path, monkeypatch, {
        "priority": "warranty", "objection": "condition", "needs_clarification": False,
    })
    decision = await service.respond("Tenho medo de comprar um iPhone seminovo")
    assert calls == [("SalesPlan", "low")]
    assert service.faq.get("warranty") in decision.reply
    assert not decision.handoff


@pytest.mark.asyncio
async def test_direct_plan_avoids_second_call(tmp_path, monkeypatch):
    service, calls = _stocked_agent(tmp_path, monkeypatch, TurnInterpretation(
        intents=["photos", "installments"], photo_product="iPhone 15 azul 128 GB",
        installment_product="iPhone 15 azul 128 GB", confidence="high",
    ))
    async def unexpected(*args, **kwargs):
        pytest.fail("unnecessary second call")
    monkeypatch.setattr(service, "_run_customer_agent", unexpected)
    decision = await service.respond("Me manda fotos do iPhone 15 azul 128 GB e simula em 12x")
    assert len(calls) == 1
    assert decision.image_urls == ["https://photos.example/Azul-128.jpg"]
    assert "18x de " in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("payment,expected", [
    ("metade no Pix e metade no cartão", "1.600"),
    ("1000 no Pix e o restante no cartão", "2.200"),
])
async def test_contextual_split_payments(tmp_path, monkeypatch, payment, expected):
    service, calls, _ = _planned_agent(tmp_path, monkeypatch, ["installments"])
    decision = await service.respond("Simula o segundo com " + payment, [_OFFERS])
    assert len(calls) == 1
    assert expected in decision.reply
    assert all(f"{n}x de " in decision.reply for n in range(1, 19))


@pytest.mark.asyncio
async def test_economy_skips_optional_plans_and_lowers_effort(tmp_path, monkeypatch):
    from app.llm_usage import measure_conversation
    from app.service_plans import service_plan
    service, calls, _ = _planned_agent(tmp_path, monkeypatch, ["photos", "installments"])
    with measure_conversation() as usage:
        usage.previous = usage.threshold = 5000
        assert await service_plan(service, "Recomenda um iPhone até 3000?", None) is None
        result = await service.respond("Manda fotos do segundo e simula em 12x", [_OFFERS])
        assert calls[0][0] == "low" and usage.requests == 1
        assert "18x de " in result.reply


@pytest.mark.asyncio
async def test_budget_reply_keeps_previous_recommendation_constraints(tmp_path, monkeypatch):
    service, calls = _service_with_plan(tmp_path, monkeypatch, {
        "priority": "battery", "objection": "none", "needs_clarification": False,
    })
    for item, health in zip(service.cache.items, [90, 100, 94]):
        item.battery_health = health
    request = "Me indica um iPhone com bateria acima de 90%?"
    first = await service.respond(request)
    result = await service.respond("3,3 mil", [
        {"role": "user", "content": request}, {"role": "assistant", "content": first.reply},
    ])
    assert calls == [("SalesPlan", "medium")]
    assert result.product_references == ["15-azul-128"]
    assert "94%" in result.reply


@pytest.mark.asyncio
async def test_offer_advice_never_replaces_a_requested_model(tmp_path, monkeypatch):
    service, _ = _service_with_plan(tmp_path, monkeypatch, {
        "priority": "price", "objection": "none", "needs_clarification": False,
    })
    result = await service.respond("Me recomenda um iPhone 14 até 4000?")
    assert not result.product_references and "iPhone 15" not in result.reply


@pytest.mark.asyncio
async def test_policy_handoff_and_disabled_paths(tmp_path, monkeypatch):
    from app.service_plans import service_plan
    service, calls = _service_with_plan(tmp_path, monkeypatch, {
        "topics": ["delivery"], "uncertain": True, "needs_human": True,
    })
    result = await service.respond("Vocês entregam e emitem nota fiscal?")
    assert result.handoff
    service.settings.policy_planning_enabled = False
    assert await service_plan(service, "Vocês entregam e emitem nota fiscal?", []) is None
    assert await service_plan(service, "Me indica uma capinha para iPhone até 50?", []) is None
    service.settings.sales_advice_enabled = False
    assert await service_plan(service, "Recomenda algum iPhone até 3000?", []) is None
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_sales_carries_customer_filters_without_using_assistant_alternatives(tmp_path, monkeypatch):
    service, _ = _service_with_plan(tmp_path, monkeypatch, {
        "priority": "price", "objection": "none", "needs_clarification": False,
    })
    history = [
        {"role": "user", "content": "Quero um iPhone lacrado de 256 GB até 3500"},
        _OFFERS,
    ]
    decision = await service.respond("Que iPhone você recomenda?", history)
    assert not decision.product_references
    history[0]["content"] = "Quero iPhone 15 preto seminovo de 256 GB até 3500"
    decision = await service.respond("Que iPhone você recomenda?", history)
    assert decision.product_references == ["15-preto-256"]


@pytest.mark.asyncio
async def test_condition_check_keeps_handoff_with_multiple_faqs(tmp_path, monkeypatch):
    service, calls = _service_with_plan(tmp_path, monkeypatch, {
        "topics": ["warranty", "accessories"], "needs_human": False, "uncertain": False,
    })
    decision = await service.respond("Tem riscos na tela? Qual a garantia? Acompanha cabo?", [_OFFERS])
    assert decision.handoff
    assert not calls


@pytest.mark.asyncio
async def test_half_pix_as_entry_does_not_ask_for_amount(tmp_path, monkeypatch):
    service, calls, _ = _planned_agent(tmp_path, monkeypatch, ["installments"])
    decision = await service.respond("Simula o segundo com metade no Pix de entrada e metade no cartão", [_OFFERS])
    assert len(calls) == 1
    assert "1.600" in decision.reply and "18x de " in decision.reply


@pytest.mark.asyncio
async def test_monthly_ceiling_bypasses_sales_plan(tmp_path, monkeypatch):
    service, calls = _service_with_plan(tmp_path, monkeypatch, {
        "priority": "price", "objection": "none", "needs_clarification": False,
    })
    result = await service.respond("Quero um iPhone em 12x de até 350, qual recomenda?")
    assert not calls
    assert result.product_references and "12x" in result.reply


@pytest.mark.asyncio
async def test_sales_plan_does_not_fetch_attachments(tmp_path, monkeypatch):
    service, _ = _service_with_plan(tmp_path, monkeypatch, {
        "priority": "price", "objection": "none", "needs_clarification": False,
    })
    async def unexpected(*args, **kwargs):
        pytest.fail("Recommendations must not fetch attachments")
    monkeypatch.setattr(service.cache, "_attach_remote_photos", unexpected)
    result = await service.respond("Recomenda algum iPhone até 3300?")
    assert set(result.product_references) == {"15-preto-128", "15-azul-128"}

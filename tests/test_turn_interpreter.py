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

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.adapters.openai_media import OpenAIMediaService
from app.adapters.zapi import SendResult, normalize_received_callback
from app.config import Settings
from app.runtime import build_runtime
from app.schemas import AgentDecision


@pytest.mark.asyncio
async def test_handoff_pause_and_authorized_resume_commands():
    settings = Settings(
        database_url="sqlite:///:memory:",
        openai_api_key=None,
        admin_phones="5511999999999",
        outbound_mode="disabled",
    )
    runtime = build_runtime(settings, offline=True)
    customer = "5511888888888"
    admin = "5511999999999"
    try:
        await runtime.processor.process_payload(
            {"messageId": "c1", "phone": customer, "text": {"message": "Quero falar com um atendente"}}
        )
        assert runtime.repository.get_conversation(customer).status == "human_pending"

        await runtime.processor.process_payload(
            {"messageId": "a1", "phone": admin, "text": {"message": f"#assumir {customer}"}}
        )
        assert runtime.repository.get_conversation(customer).status == "human_active"

        await runtime.processor.process_payload(
            {"messageId": "a2", "phone": admin, "text": {"message": f"#retomar {customer}"}}
        )
        assert runtime.repository.get_conversation(customer).status == "bot_active"

        await runtime.processor.process_payload(
            {"messageId": "a3", "phone": admin, "text": {"message": f"#fechar {customer}"}}
        )
        assert runtime.repository.get_conversation(customer).status == "closed"
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("followup_text", "should_stop"),
    [
        ("Quero conversar com o vendedor", True),
        ("Obrigado", False),
        ("Não quero conversar com o vendedor", False),
    ],
)
async def test_photo_batch_checks_for_new_seller_request(monkeypatch, followup_text, should_stop):
    settings = Settings(database_url="sqlite:///:memory:", outbound_mode="disabled")
    runtime = build_runtime(settings, offline=True)
    customer = "5541999998888"
    first = {"messageId": "photos", "phone": customer, "text": {"message": "Tem foto?"}}
    followup = {"messageId": "followup", "phone": customer, "text": {"message": followup_text}}
    photos = ["https://example.com/first.jpg", "https://example.com/second.jpg"]
    agent = runtime.processor.agent
    real_respond = agent.respond
    sent = []

    async def respond(text, **kwargs):
        if text == "Tem foto?":
            return AgentDecision(reply="Seguem as fotos", image_urls=photos)
        return await real_respond(text, **kwargs)

    async def send_image(phone, url, **kwargs):
        sent.append(url)
        if len(sent) == 1:
            runtime.repository.register_inbound_event("followup", followup)
        return SendResult(sent=True, suppressed=False, provider_message_id=f"out-{len(sent)}")

    monkeypatch.setattr(agent, "respond", respond)
    monkeypatch.setattr(runtime.processor.zapi, "send_image", send_image)
    try:
        runtime.repository.register_inbound_event(normalize_received_callback(first).event_id, first)
        await runtime.processor.process_payload(first)
        if should_stop:
            assert sent == photos[:1]
            await runtime.processor.process_payload(followup)
            assert runtime.repository.get_conversation(customer).status == "human_pending"
            await runtime.processor.process_payload(
                {"messageId": "next", "phone": customer, "text": {"message": "Queria saber o preço do iPhone 16"}}
            )
            assert runtime.repository.recent_messages(customer, limit=1) == [
                {"role": "user", "content": "Queria saber o preço do iPhone 16"},
            ]
        else:
            assert sent == photos
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_audio_and_image_use_openai_only_for_transcription_or_description():
    transcription = AsyncMock(return_value=SimpleNamespace(text="iPhone treze azul"))
    vision = AsyncMock(
        return_value=SimpleNamespace(
            output_text="Possível iPhone azul; modelo incerto.",
            usage=SimpleNamespace(
                input_tokens=40,
                output_tokens=6,
                total_tokens=46,
                input_tokens_details=SimpleNamespace(cached_tokens=4),
                output_tokens_details=SimpleNamespace(reasoning_tokens=2),
            ),
        )
    )
    client = SimpleNamespace(
        audio=SimpleNamespace(transcriptions=SimpleNamespace(create=transcription)),
        responses=SimpleNamespace(create=vision),
    )
    settings = Settings(openai_api_key=None)
    usage_events = []
    media = OpenAIMediaService(settings, client=client, usage_recorder=lambda **event: usage_events.append(event))

    transcript = await media.transcribe(b"audio", "audio/ogg")
    description = await media.describe_image(b"image", "image/jpeg", "celular")

    assert transcript == "iPhone treze azul"
    assert "modelo incerto" in description
    assert transcription.await_args.kwargs["model"] == "gpt-transcribe"
    vision_args = vision.await_args.kwargs
    assert vision_args["model"] == "gpt-6-luna"
    assert vision_args["input"][0]["content"][1]["type"] == "input_image"
    assert [event["stage"] for event in usage_events] == ["audio_transcription", "image_analysis"]
    assert usage_events[0]["requests"] == 1
    assert usage_events[0]["total_tokens"] is None
    assert usage_events[1]["total_tokens"] == 46
    assert usage_events[1]["cached_input_tokens"] == 4
    assert all("prompt" not in event and "phone" not in event for event in usage_events)


@pytest.mark.asyncio
async def test_one_structured_image_call_with_no_price_or_stock_claims():
    import json
    facts = {"category": "anuncio", "brand": "Apple", "model": "iPhone 15",
             "capacity": "256 GB", "color": "azul", "condition": "seminovo",
             "battery_percent": 88, "uncertain": False}
    create = AsyncMock(return_value=SimpleNamespace(output_text=json.dumps(facts)))
    media = OpenAIMediaService(Settings(), client=SimpleNamespace(responses=SimpleNamespace(create=create)))
    description = await media.describe_image(b"image", caption="O de 3000 tem?")
    create.assert_awaited_once()
    assert create.await_args.kwargs["text"]["format"]["strict"]
    assert "iPhone 15" in description and "256 GB" in description and "88%" in description
    assert "3000" not in description
    create.return_value = SimpleNamespace(output_text=json.dumps({**facts, "model": "R$ 1500"}))
    assert "incerto" in await media.describe_image(b"image")
    media.settings.structured_images_enabled = False
    create.return_value = SimpleNamespace(output_text="modelo antigo")
    assert await media.describe_image(b"image") == "modelo antigo"
    assert "text" not in create.await_args.kwargs


@pytest.mark.asyncio
async def test_token_pressure_by_protocol_isolated_across_customers(monkeypatch):
    from app.llm_usage import record_llm_usage_safely, economy_mode
    settings = Settings(database_url="sqlite:///:memory:", outbound_mode="disabled", conversation_soft_tokens=100)
    runtime = build_runtime(settings, offline=True)
    seen = []
    async def respond(*args, **kwargs):
        seen.append(economy_mode())
        record_llm_usage_safely(None, stage="service_plan", model="mock", status="success",
                                duration_ms=30, usage={"total_tokens": 102, "requests": 1})
        return AgentDecision(reply="OK")
    monkeypatch.setattr(runtime.processor.agent, "respond", respond)
    try:
        for index, phone in enumerate(["5541999981111", "5541999982222", "5541999981111"]):
            await runtime.processor.process_payload(
                {"messageId": f"budget{index}", "phone": phone, "text": {"message": "Alguma opção?"}}
            )
        assert seen == [False, False, True]
        assert not economy_mode()
        audit = runtime.repository.list_audit_events(event_type="agent_response")[0]["detail"]
        assert audit["llm_session_tokens"] == 204
        assert audit["llm_requests"] == 1 and audit["llm_duration_ms"] == 30
    finally:
        await runtime.aclose()

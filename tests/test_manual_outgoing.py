from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.schemas import AgentDecision
from app.main import create_app
from app.runtime import build_runtime


def _settings() -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        openai_api_key=None,
        zapi_webhook_secret="secret-test",
        zapi_expected_instance_id="instance-test",
        outbound_mode="disabled",
        message_batch_wait_seconds=0,
    )


def test_webhook_queues_manual_outgoing_and_ignores_bot_echoes():
    runtime = build_runtime(_settings(), offline=True)
    app = create_app(runtime)
    phone = "5511999999999"
    manual_payload = {
        "instanceId": "instance-test",
        "type": "ReceivedCallback",
        "messageId": "manual-1",
        "phone": phone,
        "fromMe": True,
        "fromApi": False,
        "text": {"message": "Oi, sou o Luan."},
    }
    api_echo = {
        **manual_payload,
        "messageId": "robot-1",
        "fromApi": True,
        "text": {"message": "Resposta do robô."},
    }

    with TestClient(app) as client:
        first = client.post("/webhooks/zapi/secret-test", json=manual_payload)
        duplicate = client.post("/webhooks/zapi/secret-test", json=manual_payload)
        echo = client.post("/webhooks/zapi/secret-test", json=api_echo)

    assert first.status_code == 200
    assert first.json()["direction"] == "outbound"
    assert duplicate.json()["duplicate"] is True
    assert echo.json()["ignored"] is True

    claimed = runtime.repository.claim_next_job()
    assert claimed is not None
    assert claimed[1]["messageId"] == "manual-1"


async def test_whatsapp_business_greeting_does_not_hold_initial_product_question():
    runtime = build_runtime(_settings(), offline=True)
    phone = "5511888888887"
    calls: list[tuple[str, list[dict[str, str]]]] = []

    class CapturingAgent:
        async def respond(self, text, history=None, image_description=None):
            calls.append((text, list(history or [])))
            return AgentDecision(reply="Bom dia! Como posso ajudar?")

    runtime.processor.agent = CapturingAgent()
    try:
        await runtime.processor.process_batch(
            [
                {
                    "messageId": "customer-question-1",
                    "phone": phone,
                    "fromMe": False,
                    "text": {"message": "Bom dia, tem iPhone 15?"},
                },
                {
                    "messageId": "whatsapp-auto-greeting-1",
                    "phone": phone,
                    "fromMe": True,
                    "fromApi": False,
                    "text": {
                        "message": "Cwb.iphones agradece seu contato. Como podemos ajudar?"
                    },
                },
            ]
        )

        assert calls == [("Bom dia, tem iPhone 15?", [])]
        ignored_events = runtime.repository.list_audit_events(
            event_type="ignored_event",
            limit=10,
        )
        assert ignored_events[0]["subject"] == phone
        assert ignored_events[0]["detail"] == {
            "reason": "whatsapp_business_greeting",
            "message_id": "whatsapp-auto-greeting-1",
        }
    finally:
        await runtime.aclose()


@pytest.mark.parametrize(
    "greeting", ["Ola bom dia", "Boa tarde", "Olá, boa tarde! Tudo bem?", "Bom dia meu amigo\nTd bem?"]
)
@pytest.mark.parametrize("business_greeted", [True, False])
async def test_standalone_greeting_keeps_bot_available_for_payment_question(greeting, business_greeted):
    runtime = build_runtime(_settings())
    phone = "5511888888887"
    runtime.processor._send_customer = AsyncMock()
    runtime.processor._notify_admins = AsyncMock()
    incoming = {
        "phone": phone,
        "fromMe": False,
    }
    auto_greeting = {
        **incoming,
        "messageId": "business-greeting",
        "fromMe": True,
        "fromApi": False,
        "text": {"message": "Cwb.iphones agradece seu contato. Como podemos ajudar?"},
    }
    try:
        batch = [{**incoming, "messageId": "greeting", "text": {"message": greeting}}]
        if business_greeted:
            batch.append(auto_greeting)
        await runtime.processor.process_batch(batch)
        assert runtime.repository.recent_messages(phone, limit=1)[0]["content"] == greeting
        await runtime.processor.process_batch([
            {
                **incoming,
                "messageId": "payment",
                "text": {"message": "Boa tarde! Vocês parcelam no boleto?"},
            },
        ])

        replies = [
            call.args[1] for call in runtime.processor._send_customer.await_args_list
        ]
        assert len(replies) == (1 if business_greeted else 2)
        if not business_greeted:
            assert "Como posso te ajudar?" in replies[0]
        assert "Não parcelamos no boleto" in replies[-1]
        runtime.processor._notify_admins.assert_not_awaited()
    finally:
        await runtime.aclose()


@pytest.mark.parametrize("hold", [None, "paused", "human_active", "human_pending", "closed"])
async def test_native_welcome_suppresses_second_greeting_and_preserves_controls(hold):
    runtime = build_runtime(_settings(), offline=True)
    phone = "5511000000019"
    inbound = {
        "phone": phone, "messageId": "greet-01", "fromMe": False,
        "text": {"message": "Oi bom dia"},
    }
    native_welcome = {
        "phone": phone, "messageId": "business-01", "fromMe": True, "fromApi": False,
        "text": {"message": "Cwb.iphones agradece seu contato. Como podemos ajudar?"},
    }
    try:
        if hold == "paused":
            runtime.repository.set_bot_control_state("paused", "Teste", "admin")
        elif hold:
            runtime.repository.set_conversation_status(phone, hold)

        for _ in range(2):
            await runtime.processor.process_batch([inbound, native_welcome])

        detail = runtime.repository.conversation_detail(phone)
        outbound = [m for m in detail["messages"] if m["direction"] == "outbound"]
        assert outbound == []
        assert runtime.repository.get_conversation(phone).status == (
            hold if hold and hold != "paused" else "bot_active"
        )
    finally:
        await runtime.aclose()


@pytest.mark.parametrize("with_image", [True, False])
async def test_original_box_question_routes_to_unit_confirmation(with_image):
    runtime = build_runtime(_settings(), offline=True)
    processor = runtime.processor
    processor._send_customer = AsyncMock()
    processor._notify_admins = AsyncMock()
    processor.zapi.download_media = AsyncMock(return_value=(b"image", "image/jpeg"))
    offer = "iPhone 16 Pro — 256 GB — Titânio Branco — 96% — R$ 4.900,00"
    processor.media = SimpleNamespace(describe_image=AsyncMock(return_value=offer))
    phone = "5511888888887"
    try:
        await processor.process_batch([
            {"phone": phone, "messageId": "hello", "text": {"message": "Bom dia"}},
            {
                "phone": phone,
                "messageId": "welcome",
                "fromMe": True,
                "text": {"message": "Cwb.iphones agradece seu contato. Como podemos ajudar?"},
            },
        ])
        processor._send_customer.assert_not_awaited()
        if with_image:
            question = {"image": {
                "imageUrl": "https://incoming.example/ad.jpg",
                "caption": "Esse aparelho possui caixa original e acessórios?",
            }}
        else:
            runtime.repository.add_message(
                phone, direction="outbound", kind="text", text=offer,
                provider_message_id="catalog-reply",
            )
            question = {"text": {"message": "Possui caixa original e acessórios?"}}
        await processor.process_payload({"phone": phone, "messageId": "question", **question})
        await processor.process_payload({
            "phone": phone, "messageId": "repeat",
            "text": {"message": "Possui caixa original e acessórios?"},
        })

        processor._send_customer.assert_awaited_once()
        reply = processor._send_customer.await_args.args[1]
        assert "atendente confirmar" in reply
        assert "caixa original" in reply and "acessórios" in reply
        assert "lista de avaliação" not in reply and "R$" not in reply
        assert processor._send_customer.await_args.kwargs["image_urls"] == []
        processor._notify_admins.assert_awaited_once()
        assert processor._notify_admins.await_args.args[1].startswith("Confirmar caixa original")
        assert any(
            offer in entry["content"]
            for entry in processor._notify_admins.await_args.kwargs["history"]
        )
        assert runtime.repository.get_conversation(phone).status == "human_pending"
    finally:
        await runtime.aclose()


@pytest.mark.parametrize("away_first", [False, True])
async def test_business_away_message_does_not_suppress_bot_greeting(away_first):
    runtime = build_runtime(_settings(), offline=True)
    phone = "5511888888887"
    runtime.processor._send_customer = AsyncMock()
    greeting = {
        "phone": phone,
        "messageId": "customer-greeting",
        "fromMe": False,
        "text": {"message": "Oiiii"},
    }
    business_greeting = {
        "phone": phone,
        "messageId": "business-greeting",
        "fromMe": True,
        "text": {"message": "Cwb.iphones agradece seu contato. Como podemos ajudar?"},
    }
    away_message = {
        "phone": phone,
        "messageId": "business-away",
        "fromMe": True,
        "text": {
            "message": (
                "Agradecemos sua mensagem. Não estamos disponíveis no momento, "
                "mas entraremos em contato assim que possível."
            ),
        },
    }
    automatic_replies = (
        [away_message, business_greeting] if away_first else [business_greeting, away_message]
    )
    try:
        await runtime.processor.process_batch([greeting, *automatic_replies])

        runtime.processor._send_customer.assert_awaited_once()
        assert "Como posso te ajudar?" in runtime.processor._send_customer.await_args.args[1]
        assert runtime.repository.get_conversation(phone).status == "bot_active"
    finally:
        await runtime.aclose()


async def test_manual_message_becomes_context_and_holds_pending_bot_reply():
    runtime = build_runtime(_settings(), offline=True)
    phone = "5511888888888"
    calls: list[tuple[str, list[dict[str, str]]]] = []

    class CapturingAgent:
        async def respond(self, text, history=None, image_description=None):
            calls.append((text, list(history or [])))
            return AgentDecision(reply="Pode deixar, vou verificar.")

    runtime.processor.agent = CapturingAgent()
    try:
        await runtime.processor.process_batch(
            [
                {
                    "messageId": "customer-1",
                    "phone": phone,
                    "fromMe": False,
                    "text": {"message": "Tem iPhone 15?"},
                },
                {
                    "messageId": "manual-2",
                    "phone": phone,
                    "fromMe": True,
                    "fromApi": False,
                    "text": {"message": "Oi, sou o Luan. Vou verificar para você."},
                },
            ]
        )

        assert calls == []
        detail = runtime.repository.conversation_detail(phone)
        assert detail is not None
        assert [item["direction"] for item in detail["messages"]] == ["inbound", "outbound"]
        assert detail["messages"][1]["origin"] == "manual_whatsapp"

        await runtime.processor.process_batch(
            [{"messageId": "customer-2", "phone": phone, "text": {"message": "E o preço?"}}]
        )

        assert len(calls) == 1
        assert calls[0][0] == "E o preço?"
        assert {"role": "assistant", "content": "Oi, sou o Luan. Vou verificar para você."} in calls[0][1]
    finally:
        await runtime.aclose()


async def test_manual_outgoing_audio_is_skipped_but_customer_audio_is_transcribed():
    runtime = build_runtime(_settings(), offline=True)
    phone = "5511777777777"
    transcribe = AsyncMock(return_value="Quero saber o preço do aparelho.")
    download_media = AsyncMock(return_value=(b"audio-bytes", "audio/ogg"))
    runtime.processor.media = SimpleNamespace(transcribe=transcribe)
    runtime.processor.zapi.download_media = download_media

    try:
        await runtime.processor.process_payload(
            {
                "messageId": "manual-audio-1",
                "phone": phone,
                "fromMe": True,
                "fromApi": False,
                "audio": {"audioUrl": "https://example.test/manual.ogg", "mimeType": "audio/ogg"},
            }
        )

        transcribe.assert_not_awaited()
        download_media.assert_not_awaited()

        await runtime.processor.process_payload(
            {
                "messageId": "customer-audio-1",
                "phone": phone,
                "fromMe": False,
                "audio": {"audioUrl": "https://example.test/customer.ogg", "mimeType": "audio/ogg"},
            }
        )

        transcribe.assert_awaited_once_with(b"audio-bytes", "audio/ogg")
        download_media.assert_awaited_once_with("https://example.test/customer.ogg")
        detail = runtime.repository.conversation_detail(phone)
        assert detail is not None
        assert detail["messages"][0]["text"] == (
            "[Áudio enviado manualmente pelo atendimento; conteúdo não transcrito.]"
        )
        assert detail["messages"][1]["text"] == "Quero saber o preço do aparelho."
    finally:
        await runtime.aclose()


async def test_manual_message_context_is_reused_when_zapi_switches_from_lid_to_phone():
    runtime = build_runtime(_settings(), offline=True)
    app = create_app(runtime)
    customer_phone = "5511000000001"
    peer_lid = "999999999999999@lid"
    calls: list[tuple[str, list[dict[str, str]]]] = []

    class CapturingAgent:
        async def respond(self, text, history=None, image_description=None):
            calls.append((text, list(history or [])))
            return AgentDecision(reply="Você mencionou a cor azul.")

    runtime.processor.agent = CapturingAgent()
    manual_payload = {
        "instanceId": "instance-test",
        "type": "ReceivedCallback",
        "messageId": "manual-lid-1",
        "phone": peer_lid.removesuffix("@lid"),
        "fromMe": True,
        "fromApi": False,
        "text": {"message": "Para teste, prefiro a cor azul."},
    }
    customer_payload = {
        "instanceId": "instance-test",
        "type": "ReceivedCallback",
        "messageId": "customer-lid-2",
        "phone": customer_phone,
        "senderLid": peer_lid,
        "chatLid": peer_lid,
        "fromMe": False,
        "text": {"message": "Qual cor você mencionou?"},
    }

    try:
        with TestClient(app) as client:
            manual = client.post("/webhooks/zapi/secret-test", json=manual_payload)
            assert manual.status_code == 200
            assert manual.json()["direction"] == "outbound"

            claimed = runtime.repository.claim_next_job(include_attempt=True)
            assert claimed is not None
            job_id, payload, attempt = claimed
            batch_payloads = payload.get("_batch_payloads")
            await runtime.processor.process_batch(
                batch_payloads if isinstance(batch_payloads, list) else [payload]
            )
            runtime.repository.finish_job(job_id, expected_attempts=attempt)

            customer = client.post("/webhooks/zapi/secret-test", json=customer_payload)
            assert customer.status_code == 200

            claimed = runtime.repository.claim_next_job(include_attempt=True)
            assert claimed is not None
            job_id, payload, attempt = claimed
            batch_payloads = payload.get("_batch_payloads")
            await runtime.processor.process_batch(
                batch_payloads if isinstance(batch_payloads, list) else [payload]
            )
            runtime.repository.finish_job(job_id, expected_attempts=attempt)

        assert len(calls) == 1
        assert calls[0][0] == "Qual cor você mencionou?"
        assert {
            "role": "assistant",
            "content": "Para teste, prefiro a cor azul.",
        } in calls[0][1]

        detail = runtime.repository.conversation_detail(customer_phone)
        assert detail is not None
        assert any(
            item["origin"] == "manual_whatsapp"
            and item["text"] == "Para teste, prefiro a cor azul."
            for item in detail["messages"]
        )
    finally:
        await runtime.aclose()


async def test_existing_lid_conversation_is_adopted_without_a_saved_alias():
    runtime = build_runtime(_settings(), offline=True)
    legacy_lid = "888888888888888"
    customer_phone = "5511000000002"
    try:
        runtime.repository.add_message(
            legacy_lid,
            direction="outbound",
            kind="text",
            text="Mensagem manual registrada antes da associação de LID.",
            raw={"origin": "manual_whatsapp"},
        )

        canonical_phone = runtime.repository.resolve_callback_phone(
            customer_phone,
            (("lid", legacy_lid),),
            from_me=False,
        )

        assert canonical_phone == customer_phone
        assert {
            "role": "assistant",
            "content": "Mensagem manual registrada antes da associação de LID.",
        } in runtime.repository.recent_messages(customer_phone)
        detail = runtime.repository.conversation_detail(customer_phone)
        assert detail is not None
        assert detail["messages"][0]["origin"] == "manual_whatsapp"
    finally:
        await runtime.aclose()

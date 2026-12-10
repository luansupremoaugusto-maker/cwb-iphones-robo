from __future__ import annotations

from datetime import timedelta
import time

import pytest
from sqlalchemy.orm import Session

from app.agent import DEVICE_REPAIR_HISTORY_REASON
from app.config import Settings
from app.runtime import build_runtime
from app.schemas import AgentDecision, InventoryItem
from app.storage.database import MessageBatchRecord, MessageRecord, Repository, build_engine, utc_now


@pytest.mark.asyncio
async def test_ad_repair_history_handoff_still_answers_general_delivery(monkeypatch):
    settings = Settings(
        database_url="sqlite:///:memory:",
        openai_api_key=None,
        mercado_phone_api_key=None,
        outbound_mode="disabled",
    )
    runtime = build_runtime(settings, offline=True)
    phone = "5541999999999"
    prepare_input = runtime.processor._prepare_input

    async def prepare_ad(incoming):
        if incoming.kind == "image":
            return (
                incoming.caption,
                "Anúncio da loja: iPhone 14 Pro, 1 TB, Preto Espacial, 93% de bateria.",
            )
        return await prepare_input(incoming)

    monkeypatch.setattr(runtime.processor, "_prepare_input", prepare_ad)

    def text_message(message_id, message):
        return {"messageId": message_id, "phone": phone, "text": {"message": message}}

    try:
        await runtime.processor.process_payload(text_message("greeting", "Boa tarde! Tudo bem?"))
        await runtime.processor.process_batch(
            [
                {
                    "messageId": "ad",
                    "phone": phone,
                    "image": {
                        "caption": "Já passou por algum conserto?",
                        "imageUrl": "https://example.com/ad.jpg",
                    },
                },
                text_message("battery", "A bateria é original?"),
            ],
        )
        await runtime.processor.process_payload(text_message("ack", "Ok"))
        await runtime.processor.process_payload(text_message("delivery", "Vocês entregam?"))
        await runtime.processor.process_payload(text_message("followup", "Oi?"))

        conversation = runtime.repository.get_conversation(phone)
        assert conversation.status == "human_pending"
        assert conversation.paused_reason == DEVICE_REPAIR_HISTORY_REASON
        history = runtime.repository.recent_messages(phone, limit=12)
        replies = [entry["content"] for entry in history if entry["role"] == "assistant"]
        assert len(replies) == 3
        assert "passou por conserto e se a bateria é original" in replies[1]
        assert "motoboy" in replies[2].lower()
        assert "sedex" in replies[2].lower()

        runtime.repository.set_conversation_status(phone, "human_active", DEVICE_REPAIR_HISTORY_REASON)
        await runtime.processor.process_payload(text_message("human-delivery", "Vocês entregam?"))
        history = runtime.repository.recent_messages(phone, limit=15)
        assert [entry["content"] for entry in history if entry["role"] == "assistant"] == replies
    finally:
        await runtime.aclose()


def test_debounce_batch_waits_and_coalesces_events():
    repository = Repository(build_engine("sqlite:///:memory:"))
    repository.initialize()

    first_id, _ = repository.register_inbound_event("batch-1", {"messageId": "m1", "phone": "5511999999999"})
    second_id, _ = repository.register_inbound_event("batch-2", {"messageId": "m2", "phone": "5511999999999"})
    first_job = repository.enqueue_job(first_id, phone="5511999999999", debounce_seconds=10)
    assert repository.claim_next_job() is None

    second_job = repository.enqueue_job(second_id, phone="5511999999999", debounce_seconds=10)
    assert second_job == first_job

    with Session(repository.engine) as session:
        batch = session.get(MessageBatchRecord, first_job)
        assert batch is not None
        batch.available_at = utc_now() - timedelta(seconds=1)
        session.commit()

    claimed = repository.claim_next_job()
    assert claimed is not None
    assert claimed[0] == -first_job
    assert [item["messageId"] for item in claimed[1]["_batch_payloads"]] == ["m1", "m2"]


@pytest.mark.asyncio
async def test_processor_calls_agent_once_and_sends_one_reply_for_batch():
    settings = Settings(
        database_url="sqlite:///:memory:",
        openai_api_key=None,
        mercado_phone_api_key=None,
        outbound_mode="disabled",
    )
    runtime = build_runtime(settings, offline=True)
    calls: list[str] = []

    class FakeAgent:
        async def respond(self, text, history=None, image_description=None):
            calls.append(text)
            return AgentDecision(reply="Recebi suas mensagens juntas.")

    runtime.processor.agent = FakeAgent()
    try:
        await runtime.processor.process_batch(
            [
                {"messageId": "b1", "phone": "5511888888888", "text": {"message": "Oi"}},
                {"messageId": "b2", "phone": "5511888888888", "text": {"message": "Quero um iPhone 15"}},
            ]
        )
        assert calls == ["Oi\nQuero um iPhone 15"]
        await runtime.processor.process_batch(
            [
                {"messageId": "b3", "phone": "5511888888888", "text": {"message": "."}},
                {"messageId": "b4", "phone": "5511888888888", "text": {"message": "."}},
            ]
        )
        assert calls == ["Oi\nQuero um iPhone 15"]
        history = runtime.repository.recent_messages("5511888888888", limit=10)
        assert [item["role"] for item in history].count("user") == 4
        assert [item["role"] for item in history].count("assistant") == 1
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_processor_drops_old_topic_from_context_after_long_idle_gap():
    settings = Settings(
        database_url="sqlite:///:memory:",
        openai_api_key=None,
        mercado_phone_api_key=None,
        outbound_mode="disabled",
    )
    runtime = build_runtime(settings, offline=True)
    customer = "5511888888888"
    now = utc_now()
    runtime.repository.add_message(
        customer, "inbound", "text", "Tem M5 1T prata?"
    )
    runtime.repository.add_message(
        customer, "outbound", "text", "MacBook Air M5 prata, SSD 1 TB."
    )
    runtime.repository.add_message(customer, "inbound", "text", "Oiii")
    runtime.repository.add_message(
        customer,
        "outbound",
        "text",
        "Agradecemos sua mensagem. Não estamos disponíveis no momento.",
    )
    with Session(runtime.repository.engine) as session:
        records = session.query(MessageRecord).order_by(MessageRecord.id).all()
        records[0].created_at = now - timedelta(hours=21, minutes=10)
        records[1].created_at = now - timedelta(hours=21, minutes=9)
        records[2].created_at = now - timedelta(minutes=2)
        records[3].created_at = now - timedelta(minutes=1)
        session.commit()

    observed_history: list[list[dict[str, str]]] = []

    class CapturingAgent:
        async def respond(self, text, history=None, image_description=None):
            observed_history.append(list(history or []))
            return AgentDecision(reply="Hoje estamos fechados.")

    runtime.processor.agent = CapturingAgent()
    try:
        await runtime.processor.process_batch(
            [
                {
                    "messageId": "new-topic-after-idle",
                    "phone": customer,
                    "text": {"message": "Hoje você trabalha?"},
                }
            ]
        )
    finally:
        await runtime.aclose()

    assert observed_history == [
        [
            {"role": "user", "content": "Oiii"},
            {
                "role": "assistant",
                "content": "Agradecemos sua mensagem. Não estamos disponíveis no momento.",
            },
        ]
    ]


@pytest.mark.asyncio
async def test_processor_records_agent_failure_in_the_conversation_trace():
    settings = Settings(
        database_url="sqlite:///:memory:",
        openai_api_key=None,
        mercado_phone_api_key=None,
        outbound_mode="disabled",
    )
    runtime = build_runtime(settings, offline=True)

    class FailingAgent:
        async def respond(self, text, history=None, image_description=None):
            raise RuntimeError("simulated agent failure")

    runtime.processor.agent = FailingAgent()
    customer = "5511888888888"
    try:
        await runtime.processor.process_payload(
            {
                "messageId": "agent-error-1",
                "phone": customer,
                "text": {"message": "Quero saber o preço."},
            }
        )
        detail = runtime.repository.conversation_detail(customer)
    finally:
        await runtime.aclose()

    assert detail is not None
    agent_errors = [event for event in detail["audit"] if event["event_type"] == "agent_error"]
    assert len(agent_errors) == 1
    assert agent_errors[0]["detail"]["error_type"] == "RuntimeError"
    assert agent_errors[0]["detail"]["protocol"] == detail["protocol"]
    assert agent_errors[0]["detail"]["message_ids"] == [detail["messages"][0]["id"]]
    assert detail["diagnostics"]["error_count"] == 1


@pytest.mark.asyncio
async def test_processor_records_media_failure_in_the_conversation_trace():
    settings = Settings(
        database_url="sqlite:///:memory:",
        openai_api_key=None,
        mercado_phone_api_key=None,
        outbound_mode="disabled",
    )
    runtime = build_runtime(settings, offline=True)
    customer = "5511888888888"
    try:
        await runtime.processor.process_payload(
            {
                "messageId": "media-error-1",
                "phone": customer,
                "audio": {"audioUrl": "https://example.test/audio.ogg"},
            }
        )
        detail = runtime.repository.conversation_detail(customer)
    finally:
        await runtime.aclose()

    assert detail is not None
    media_errors = [event for event in detail["audit"] if event["event_type"] == "media_error"]
    assert len(media_errors) == 1
    assert media_errors[0]["detail"]["error_type"] == "OpenAIMediaError"
    assert media_errors[0]["detail"]["protocol"] == detail["protocol"]


@pytest.mark.asyncio
async def test_processor_answers_interest_and_availability_for_ad_in_same_batch():
    settings = Settings(
        database_url="sqlite:///:memory:",
        openai_api_key=None,
        mercado_phone_api_key=None,
        outbound_mode="disabled",
    )
    runtime = build_runtime(settings, offline=True)
    customer = "5511888888888"
    runtime.cache.items = [
        InventoryItem(
            external_id="14-pro-512",
            name="iPhone 14 Pro",
            capacity="512 GB",
            color="Preto Espacial",
            condition="Seminovo",
            availability="Disponível para venda",
            quantity=1,
            price_brl=3320,
            source="mercado_phone",
            search_text="iphone 14 pro 512 gb preto espacial seminovo",
        )
    ]
    runtime.cache.last_refresh = time.time()

    class Media:
        async def describe_image(self, _content, _mime_type=None, _caption=""):
            return (
                "Anúncio: iPhone 14 Pro 1 TB preto espacial, bateria 100%, "
                "R$ 3.400,00 à vista ou 18x de R$ 233,77."
            )

    async def download_media(_url):
        return b"image", "image/jpeg"

    runtime.processor.media = Media()
    runtime.processor.zapi.download_media = download_media
    try:
        await runtime.processor.process_batch(
            [
                {
                    "messageId": "offer",
                    "phone": customer,
                    "image": {
                        "imageUrl": "https://incoming.example/ad.jpg",
                        "caption": "Gostaria de mais informações sobre o financiamento. Teria juros?",
                    },
                },
                {
                    "messageId": "stock",
                    "phone": customer,
                    "text": {"message": "E gostaria de saber se esse está disponível"},
                },
            ]
        )
        history = runtime.repository.recent_messages(customer, limit=10)
        replies = [item["content"] for item in history if item["role"] == "assistant"]
        assert len(replies) == 1
        assert "juros da máquina" in replies[0]
        assert "1TB" in replies[0].replace(" ", "")
        assert "não localizei" in replies[0].lower()
        assert "512 GB" not in replies[0]
        assert "Qual modelo" not in replies[0]
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_processor_persists_image_context_for_followup_photo_request():
    settings = Settings(
        database_url="sqlite:///:memory:",
        openai_api_key=None,
        mercado_phone_api_key=None,
        outbound_mode="disabled",
    )
    runtime = build_runtime(settings, offline=True)
    customer = "5511888888888"
    iphone_13_pro = InventoryItem(
        external_id="13-pro-silver-256",
        name="IPHONE 13 PRO",
        category="Celular",
        capacity="256GB",
        color="PRATEADO",
        colors="PRATEADO",
        condition="SEMINOVO",
        availability="Disponivel para venda",
        quantity=1,
        price_brl=2550,
        search_text="iphone 13 pro prateado 256 gb celular seminovo",
        photo_urls=["https://photos.example/iphone-13-pro-256.jpg"],
    )
    iphone_14_plus = iphone_13_pro.model_copy(
        update={
            "external_id": "14-plus-blue-128",
            "name": "IPHONE 14 PLUS",
            "capacity": "128GB",
            "color": "AZUL",
            "colors": "AZUL",
            "search_text": "iphone 14 plus azul 128 gb celular seminovo",
            "photo_urls": ["https://photos.example/iphone-14-plus-128.jpg"],
        }
    )
    runtime.cache.items = [iphone_13_pro, iphone_14_plus]
    runtime.cache.last_refresh = time.time()

    class FakeMedia:
        async def describe_image(self, _content, _mime_type=None, _caption=""):
            return "Screenshot listing for iPhone 13 Pro 256GB silver."

    async def fake_download_media(_url):
        return b"image", "image/jpeg"

    runtime.processor.media = FakeMedia()
    runtime.processor.zapi.download_media = fake_download_media
    try:
        await runtime.processor.process_payload(
            {
                "messageId": "photo-13-pro",
                "phone": customer,
                "image": {"imageUrl": "https://incoming.example/photo.jpg", "caption": ""},
            }
        )

        history = runtime.repository.recent_messages(customer, limit=10)
        assert any(
            item["role"] == "user"
            and "Descricao visual da imagem recebida" in item["content"]
            and "iPhone 13 Pro 256GB" in item["content"]
            for item in history
        )

        await runtime.processor.process_payload(
            {
                "messageId": "photo-followup",
                "phone": customer,
                "text": {"message": "Mande foto ou video"},
            }
        )

        outbound_texts = [
            item["content"]
            for item in runtime.repository.recent_messages(customer, limit=20)
            if item["role"] == "assistant" and item["content"]
        ]
        assert "IPHONE 13 PRO" in outbound_texts[-1]
        assert "14 PLUS" not in outbound_texts[-1]
    finally:
        await runtime.aclose()

@pytest.mark.parametrize("batched", [True, False])
@pytest.mark.asyncio
async def test_installment_uses_the_quoted_iphone_and_lists_all_card_options(batched):
    settings = Settings(database_url="sqlite:///:memory:", outbound_mode="disabled")
    runtime = build_runtime(settings, offline=True)
    customer = "5511888888888"
    runtime.cache.items = [
        InventoryItem(
            external_id=message_id,
            name=name,
            category="Celular",
            capacity=capacity,
            condition="Seminovo",
            color=color,
            battery_health=battery,
            availability="Disponível para venda",
            quantity=1,
            price_brl=price,
            search_text=f"{name} {capacity} {color} seminovo",
        )
        for message_id, name, capacity, color, battery, price in (
            ("offer-pro", "iPhone 15 Pro", "128 GB", "Titânio Natural", 100, 3870),
            ("offer-max", "iPhone 15 Pro Max", "256 GB", "Titânio Preto", 88, 4350),
        )
    ]
    runtime.cache.last_refresh = time.time()
    runtime.repository.add_message(
        customer, "outbound", "text",
        "Sim! Temos disponível o iPhone 15 Pro seminovo, 128 GB, titânio natural, "
        "com saúde da bateria em 100%. Está por R$ 3.870 😊",
        provider_message_id="offer-pro",
    )
    runtime.repository.add_message(
        customer, "outbound", "text",
        "O iPhone 15 Pro Max seminovo de 256 GB, titânio preto, está disponível "
        "com bateria em 88%, por R$ 4.350.",
        provider_message_id="offer-max",
    )
    try:
        fee = {
            "messageId": "fee",
            "phone": customer,
            "referenceMessageId": "offer-pro",
            "text": {"message": "quanto de taxa na maquininha?"},
        }
        term = {"messageId": "term", "phone": customer, "text": {"message": "em 12x"}}
        if batched:
            await runtime.processor.process_batch([fee, term])
        else:
            await runtime.processor.process_batch([fee])
            await runtime.processor.process_batch([term])
        reply = runtime.repository.recent_messages(customer)[-1]["content"]
        assert "Parcelamento do iPhone 15 Pro 128 GB" in reply
        assert "R$ 3.870,00" in reply
        assert "Pro Max" not in reply
        assert all(f"\n{count}x de R$" in reply for count in range(1, 19))
        assert "12x de R$ 375,22 (total R$ 4.502,62)" in reply
        assert "acréscimo" not in reply.lower()
        assert "juros" not in reply.lower()
    finally:
        await runtime.aclose()

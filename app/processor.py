from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict
from datetime import timedelta
from typing import Any

from app.adapters.openai_media import OpenAIMediaError
from app.adapters.zapi import SendResult, ZapiClient, ZapiError, normalize_received_callback
from app.admin import AdminCommandService, admin_role_allows
from app.agent import DEVICE_REPAIR_HISTORY_REASON, AgentService, standalone_greeting
from app.agent_rules.store import RECESS_NOTICE, _office_recess, _delivery_or_pickup_reply, _is_seller_handoff_request
from app.config import Settings, normalize_phone
from app.llm_usage import ConversationUsage, measure_conversation
from app.schemas import AgentDecision, IncomingMessage
from app.storage.database import Repository, utc_now


ADMIN_COMMAND_RE = re.compile(r"^#(assumir|retomar|fechar)\s+(\d{10,15})\s*$", re.IGNORECASE)
ADMIN_BULK_COMMAND_RE = re.compile(r"^#(retomar_todos|liberar_todos)\s*$", re.IGNORECASE)
HTTP_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
AGENT_CONTEXT_WINDOW = timedelta(hours=12)
GENERAL_DELIVERY_QUESTION_RE = re.compile(
    r"(?:(?:voces|vcs)\s+)?(?:entregam|fazem\s+entregas?|tem\s+entrega)[?.!]*"
)


def _fold_text(value: str | None) -> str:
    plain = "".join(
        char for char in unicodedata.normalize("NFKD", value or "") if not unicodedata.combining(char)
    )
    return re.sub(r"\s+", " ", plain).strip().lower()


def _whatsapp_business_auto_reply_reason(incoming: IncomingMessage) -> str | None:
    """Identify the store's WhatsApp Business greeting and away reply."""
    if not incoming.from_me or incoming.kind != "text":
        return None

    normalized = re.sub(r"[^a-z0-9]+", " ", _fold_text(incoming.text))
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if (
        "cwb iphones" in normalized
        and "agradece seu contato" in normalized
        and "como podemos ajudar" in normalized
    ):
        return "whatsapp_business_greeting"

    if (
        "agradecemos sua mensagem" in normalized
        and "nao estamos disponiveis no momento" in normalized
        and "entraremos em contato assim que possivel" in normalized
    ):
        return "whatsapp_business_away_message"

    return None


def _clean_summary_text(value: str | None, limit: int = 900) -> str:
    text = re.sub(r"\s+", " ", (value or "")).strip()
    text = re.sub(r"(?i)\bimei(?:\s*2)?\s*[:=-]?\s*[0-9A-Za-z-]{6,}", "IMEI [oculto]", text)
    text = re.sub(
        r"(?i)\b(?:sn|serial(?:number)?)\s*[:=-]?\s*[0-9A-Za-z-]{4,}",
        "serial [oculto]",
        text,
    )
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def _image_history_text(caption: str | None, description: str | None) -> str:
    """Persist only safe, text-based context derived from an inbound image."""
    parts: list[str] = []
    safe_caption = _clean_summary_text(caption, limit=500)
    safe_description = _clean_summary_text(description, limit=1200)
    if safe_caption:
        parts.append(f"Legenda da imagem: {safe_caption}")
    if safe_description:
        parts.append(f"Descricao visual da imagem recebida: {safe_description}")
    return "\n".join(parts)


def _manual_image_history_text(caption: str | None, description: str | None) -> str:
    parts: list[str] = []
    safe_caption = _clean_summary_text(caption, limit=500)
    safe_description = _clean_summary_text(description, limit=1200)
    if safe_caption:
        parts.append(f"Legenda enviada pelo atendimento: {safe_caption}")
    if safe_description:
        parts.append(f"Descrição da imagem enviada pelo atendimento: {safe_description}")
    else:
        parts.append("[Conteúdo visual da imagem não identificado.]")
    return "\n".join(parts)


def _remove_sent_image_urls(text: str, image_urls: list[str] | None) -> str:
    """Avoid repeating image attachments as clickable links in the text."""
    cleaned = text or ""
    sent_urls = [url for url in dict.fromkeys(image_urls or []) if isinstance(url, str) and url]
    if sent_urls:
        # A model/provider may format the same photo URL with a query string,
        # punctuation, or another URL variant. Once the media is being sent,
        # no raw HTTP link should remain in the accompanying text.
        cleaned = HTTP_URL_RE.sub("", cleaned)
    for image_url in sent_urls:
        cleaned = cleaned.replace(image_url, "")
    cleaned = "\n".join(line.strip() for line in cleaned.splitlines() if line.strip())
    return cleaned or "Seguem as fotos."


def _handoff_title(reason: str, context: str) -> str:
    combined = _fold_text(f"{reason} {context}")
    if any(marker in combined for marker in ("trade", "usado", "parte do pagamento", "avaliacao")):
        return "Cliente avaliando/negociando o usado"
    if "agend" in combined:
        return "Agendamento solicitado"
    if any(marker in combined for marker in ("reclamacao", "reclama", "problema", "defeito")):
        return "Cliente com problema ou reclamação"
    if any(marker in combined for marker in ("midia", "audio", "imagem")):
        return "Falha ao processar mídia"
    if "falha" in combined or "erro" in combined:
        return "Falha no atendimento automático"
    if any(marker in combined for marker in ("atendente", "humano", "pessoa")):
        return "Atendimento humano solicitado"
    return "Novo atendimento humano"


def _customer_observations(
    history: list[dict[str, str]] | None,
    current_context: str,
    limit: int = 4,
) -> list[str]:
    messages: list[str] = []
    for entry in history or []:
        if entry.get("role") != "user":
            continue
        cleaned = _clean_summary_text(entry.get("content"))
        if cleaned and cleaned not in messages:
            messages.append(cleaned)
    current = _clean_summary_text(current_context)
    if current and current not in messages:
        messages.append(current)
    return messages[-limit:]


def _build_handoff_message(
    customer_phone: str,
    reason: str,
    context: str,
    *,
    chat_name: str | None = None,
    history: list[dict[str, str]] | None = None,
) -> str:
    title = _handoff_title(reason, context)
    safe_name = _clean_summary_text(chat_name, limit=80)
    customer_label = f"{customer_phone} ({safe_name})" if safe_name else customer_phone
    observations = _customer_observations(history, context)
    observation_text = " | ".join(observations) if observations else "Contexto não disponível."

    return "\n".join(
        [
            f"🔔 {title}",
            f"Cliente: {customer_label}",
            "",
            "📋 Resumo do atendimento",
            f"• Motivo: {_clean_summary_text(reason, limit=240)}",
            f"• Obs: {observation_text}",
            "",
            f"Assuma a conversa. Use #assumir {customer_phone} para assumir.",
            f"Quando terminar, use #retomar {customer_phone} para liberar o robô.",
            f"Use #fechar {customer_phone} para encerrar a conversa.",
        ]
    )


class MessageProcessor:
    def __init__(
        self,
        settings: Settings,
        repository: Repository,
        zapi: ZapiClient,
        agent: AgentService,
        media: Any | None = None,
        photo_normalizer: Any | None = None,
    ):
        self.settings = settings
        self.repository = repository
        self.admin_commands = AdminCommandService(repository)
        self.zapi = zapi
        self.agent = agent
        self.media = media
        self.photo_normalizer = photo_normalizer

    async def process_payload(self, payload: dict[str, Any]) -> None:
        await self.process_batch([payload])

    async def process_batch(self, payloads: list[dict[str, Any]]) -> None:
        """Process all messages in one durable debounce window as one turn."""
        grouped: dict[str, list[IncomingMessage]] = defaultdict(list)
        business_greeted_phones: set[str] = set()
        business_away_phones: set[str] = set()
        for payload in payloads:
            incoming = normalize_received_callback(payload)
            if not incoming.phone:
                self.repository.audit("ignored_event", None, {"reason": "missing_phone"})
                continue
            if incoming.is_group or incoming.is_newsletter or incoming.is_status_reply:
                self.repository.audit("ignored_event", incoming.phone, {"reason": "provider_control_event"})
                continue
            if incoming.from_me:
                auto_reply_reason = _whatsapp_business_auto_reply_reason(incoming)
                if auto_reply_reason:
                    if auto_reply_reason == "whatsapp_business_greeting":
                        business_greeted_phones.add(incoming.phone)
                    elif auto_reply_reason == "whatsapp_business_away_message":
                        business_away_phones.add(incoming.phone)
                    self.repository.audit(
                        "ignored_event",
                        incoming.phone,
                        {"reason": auto_reply_reason, "message_id": incoming.message_id},
                    )
                    continue
                if incoming.from_api or self.repository.has_message_provider_id(
                    incoming.phone,
                    incoming.message_id,
                ):
                    self.repository.audit(
                        "ignored_event",
                        incoming.phone,
                        {"reason": "outbound_api_echo", "message_id": incoming.message_id},
                    )
                    continue
                pending_customer_messages = grouped.pop(incoming.phone, [])
                if pending_customer_messages:
                    await self._store_inbound_without_response(pending_customer_messages)
                await self._record_manual_outgoing(incoming)
                continue

            command = self._parse_admin_command(incoming)
            if command:
                await self._handle_admin_command(incoming.phone, command)
                continue
            grouped[incoming.phone].append(incoming)

        for phone, incoming_messages in grouped.items():
            await self._process_phone_batch(
                phone,
                incoming_messages,
                business_greeted=phone in business_greeted_phones and phone not in business_away_phones,
            )

    async def _store_inbound_without_response(self, incoming_messages: list[IncomingMessage]) -> None:
        """Save customer messages already answered manually during this debounce window."""
        phone = incoming_messages[0].phone
        stored_message_ids: list[int] = []
        for incoming in incoming_messages:
            if self.repository.has_message_provider_id(phone, incoming.message_id):
                continue
            working_text = (incoming.text or incoming.caption or "").strip()
            image_description: str | None = None
            try:
                working_text, image_description = await self._prepare_input(incoming)
            except (OpenAIMediaError, ZapiError) as exc:
                self.repository.audit(
                    "media_error",
                    phone,
                    {
                        "message_id": incoming.message_id,
                        "kind": incoming.kind,
                        "error_type": type(exc).__name__,
                        "manual_reply_in_same_batch": True,
                    },
                )

            if incoming.kind == "image":
                message_text = _image_history_text(incoming.caption, image_description)
                if not message_text:
                    message_text = "[Imagem recebida; conteúdo não identificado.]"
            elif incoming.kind == "audio":
                message_text = working_text or "[Áudio recebido; conteúdo não transcrito.]"
            else:
                message_text = working_text or (incoming.text or incoming.caption or "").strip()
                if not message_text:
                    message_text = f"[Mídia recebida: {incoming.kind}]"

            stored_message_ids.append(
                self.repository.add_message(
                    phone,
                    direction="inbound",
                    kind=incoming.kind,
                    text=message_text,
                    provider_message_id=incoming.message_id,
                    raw=self._safe_raw(incoming),
                )
            )

        self.repository.audit(
            "message_held",
            phone,
            {
                "message_ids": stored_message_ids,
                "reason": "manual_reply_in_same_batch",
                "batch_size": len(incoming_messages),
            },
        )

    async def _record_manual_outgoing(self, incoming: IncomingMessage) -> None:
        self.repository.get_or_create_conversation(incoming.phone, incoming.chat_name)
        media_error: Exception | None = None
        if incoming.kind == "audio":
            # Keep manual voice notes in history without paying to transcribe them.
            working_text = (incoming.text or incoming.caption or "").strip()
            image_description = None
        else:
            try:
                working_text, image_description = await self._prepare_input(
                    incoming,
                    caption_author="atendimento",
                )
            except (OpenAIMediaError, ZapiError) as exc:
                media_error = exc
                working_text = (incoming.text or incoming.caption or "").strip()
                image_description = None

        if incoming.kind == "image":
            stored_text = _manual_image_history_text(incoming.caption, image_description)
        elif incoming.kind == "audio":
            stored_text = (
                f"Texto associado ao áudio enviado pelo atendimento: {working_text}"
                if working_text
                else "[Áudio enviado manualmente pelo atendimento; conteúdo não transcrito.]"
            )
        else:
            stored_text = working_text or (incoming.text or incoming.caption or "").strip()
            if not stored_text:
                stored_text = f"[Mídia enviada manualmente pelo atendimento: {incoming.kind}]"

        self.repository.add_message(
            incoming.phone,
            direction="outbound",
            kind=incoming.kind,
            text=stored_text,
            provider_message_id=incoming.message_id,
            raw={**self._safe_raw(incoming), "origin": "manual_whatsapp"},
        )
        if media_error is not None:
            self.repository.audit(
                "manual_outbound_media_error",
                incoming.phone,
                {
                    "message_id": incoming.message_id,
                    "kind": incoming.kind,
                    "error_type": type(media_error).__name__,
                },
            )
        self.repository.audit(
            "manual_outbound_recorded",
            incoming.phone,
            {"message_id": incoming.message_id, "kind": incoming.kind},
        )

    async def _process_phone_batch(
        self, phone: str, incoming_messages: list[IncomingMessage], *, business_greeted: bool = False
    ) -> None:
        with measure_conversation() as usage:
            await self._respond_to_batch(phone, incoming_messages, business_greeted, usage)

    async def _respond_to_batch(
        self, phone: str, incoming_messages: list[IncomingMessage],
        business_greeted: bool, usage: ConversationUsage,
    ) -> None:
        first = incoming_messages[0]
        last = incoming_messages[-1]
        self.repository.get_or_create_conversation(phone, first.chat_name)
        previous_history = self.repository.recent_messages(
            phone,
            limit=12,
            newer_than=utc_now() - AGENT_CONTEXT_WINDOW,
        )

        for item in previous_history:
            if item["role"] == "assistant":
                item["content"] = item["content"].removeprefix(RECESS_NOTICE + "\n\n")
        stored_message_ids: list[int] = []
        for incoming in incoming_messages:
            stored_message_ids.append(
                self.repository.add_message(
                    phone,
                    direction="inbound",
                    kind=incoming.kind,
                    text=incoming.text or incoming.caption,
                    provider_message_id=incoming.message_id,
                    raw=self._safe_raw(incoming),
                )
            )

        conversation = self.repository.get_conversation(phone)
        protocol = conversation.protocol if conversation is not None else None
        control_state = self.repository.get_bot_control_state()
        if control_state["mode"] != "active":
            self.repository.audit(
                "message_held",
                phone,
                {
                    "protocol": protocol,
                    "message_ids": stored_message_ids,
                    "control_mode": control_state["mode"],
                    "control_reason": control_state.get("reason"),
                    "batch_size": len(incoming_messages),
                },
            )
            return

        if conversation and conversation.status in {"human_pending", "human_active", "closed"}:
            if (
                conversation.status == "human_pending"
                and conversation.paused_reason == DEVICE_REPAIR_HISTORY_REASON
                and len(incoming_messages) == 1
                and first.kind == "text"
                and GENERAL_DELIVERY_QUESTION_RE.fullmatch(_fold_text(first.text))
            ):
                reply = _delivery_or_pickup_reply(
                    self.agent.faq, first.text or "", force_delivery=True
                )
                await self._send_customer(first, reply)
                self.repository.audit(
                    "pending_handoff_delivery_reply",
                    phone,
                    {"protocol": protocol, "message_ids": stored_message_ids},
                )
                return
            self.repository.audit(
                "message_held",
                phone,
                {
                    "protocol": protocol,
                    "message_ids": stored_message_ids,
                    "status": conversation.status,
                    "batch_size": len(incoming_messages),
                },
            )
            return

        if business_greeted and all(
            incoming.kind == "text" and standalone_greeting(incoming.text or "")
            for incoming in incoming_messages
        ):
            # The native welcome has already answered this greeting.
            return

        if self.settings.adaptive_usage_enabled:
            usage.threshold = self.settings.conversation_soft_tokens
            if previous_history:
                try:
                    usage.previous = self.repository.recent_agent_tokens(
                        phone, protocol, utc_now() - AGENT_CONTEXT_WINDOW
                    )
                except Exception:
                    # A metrics outage must not prevent customer service.
                    usage.previous = 0
        text_parts: list[str] = []
        image_descriptions: list[str] = []
        try:
            for index, incoming in enumerate(incoming_messages):
                working_text, image_description = await self._prepare_input(incoming)
                if working_text:
                    text_parts.append(working_text)
                if image_description:
                    image_descriptions.append(image_description)
                    self.repository.update_message_text(
                        stored_message_ids[index],
                        _image_history_text(incoming.caption, image_description),
                    )
                elif incoming.kind == "audio" and working_text:
                    # Keep audio transcripts available to a later follow-up,
                    # just like image descriptions.
                    self.repository.update_message_text(
                        stored_message_ids[index],
                        working_text,
                    )
        except (OpenAIMediaError, ZapiError) as exc:
            self.repository.audit(
                "media_error",
                phone,
                {
                    "protocol": protocol,
                    "message_ids": stored_message_ids,
                    "batch_size": len(incoming_messages),
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:500],
                },
            )
            await self._send_customer(
                last,
                "Não consegui processar essa mídia agora. Vou encaminhar sua mensagem para um atendente.",
            )
            reason = str(exc)[:255]
            if self.repository.claim_human_handoff(phone, reason):
                await self._notify_admins(
                    phone,
                    "Falha ao processar mídia",
                    "\n".join(text_parts)[:900],
                    chat_name=first.chat_name,
                    history=previous_history,
                )
            else:
                self.repository.audit(
                    "handoff_notification_suppressed",
                    phone,
                    {"reason": "conversation_already_human", "handoff_reason": reason},
                )
            return

        combined_text = "\n".join(text_parts).strip()
        if not image_descriptions and re.fullmatch(r"[.\s]+", combined_text):
            return
        reference_id = next(
            (
                reference
                for incoming in reversed(incoming_messages)
                if isinstance(reference := incoming.raw.get("referenceMessageId"), str)
                and reference
            ),
            None,
        )
        if reference_id:
            referenced = self.repository.recent_messages(
                phone, limit=1, outbound_provider_id=reference_id
            )
            if referenced:
                previous_history.append({**referenced[0], "whatsapp_quote": "true"})

        combined_image_description = "\n".join(image_descriptions).strip() or None
        try:
            decision = await self.agent.respond(
                combined_text,
                history=previous_history,
                image_description=combined_image_description,
            )
        except Exception as exc:
            self.repository.audit(
                "agent_error",
                phone,
                {
                    "protocol": protocol,
                    "message_ids": stored_message_ids,
                    "batch_size": len(incoming_messages),
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:500],
                },
            )
            decision = AgentDecision(
                reply="Vou encaminhar sua mensagem para um atendente confirmar essa informação.",
                handoff=True,
                handoff_reason=f"Falha inesperada: {type(exc).__name__}",
                confidence="low",
            )

        await self._send_customer(last, decision.reply, image_urls=decision.image_urls)
        self.repository.audit(
            "agent_response",
            phone,
            {
                "protocol": protocol,
                "message_ids": stored_message_ids,
                "history_message_count": len(previous_history),
                "llm_tokens": usage.tokens,
                "llm_requests": usage.requests,
                "llm_unknown_calls": usage.unknown,
                "llm_duration_ms": usage.duration_ms,
                "llm_session_tokens": usage.previous + usage.tokens,
                "llm_economy": usage.economy,
                "handoff": decision.handoff,
                "confidence": decision.confidence,
                "reason": decision.handoff_reason,
                "batch_size": len(incoming_messages),
                "image_count": len(decision.image_urls),
                "product_references": list(decision.product_references),
                "reply_length": len(decision.reply),
            },
        )
        if decision.handoff:
            reason = decision.handoff_reason or "Atendimento humano solicitado"
            if self.repository.claim_human_handoff(phone, reason):
                handoff_history = previous_history
                if combined_image_description:
                    handoff_history = [
                        *previous_history,
                        {"role": "user", "content": combined_image_description},
                    ]
                await self._notify_admins(
                    phone,
                    reason,
                    combined_text[:900],
                    chat_name=first.chat_name,
                    history=handoff_history,
                )
            else:
                self.repository.audit(
                    "handoff_notification_suppressed",
                    phone,
                    {"reason": "conversation_already_human", "handoff_reason": reason},
                )

    @staticmethod
    def _safe_raw(incoming: IncomingMessage) -> dict[str, Any]:
        raw = dict(incoming.raw)
        for field in ("senderPhoto", "photo"):
            raw.pop(field, None)
        return {"type": raw.get("type"), "messageId": raw.get("messageId"), "kind": incoming.kind}

    @staticmethod
    def _parse_admin_command(incoming: IncomingMessage) -> tuple[str, str | None] | None:
        text = (incoming.text or "").strip()
        match = ADMIN_COMMAND_RE.match(text)
        if match:
            return match.group(1).lower(), normalize_phone(match.group(2))
        bulk_match = ADMIN_BULK_COMMAND_RE.match(text)
        if bulk_match:
            return bulk_match.group(1).lower(), None
        return None

    async def _handle_admin_command(self, sender_phone: str, command: tuple[str, str | None]) -> None:
        action, target = command
        if sender_phone not in self.settings.admin_phone_set:
            self.repository.audit("unauthorized_admin_command", sender_phone, {"action": action})
            return

        canonical_action = {
            "retomar_todos": "release_all",
            "liberar_todos": "release_all",
            "assumir": "assume",
            "retomar": "resume",
            "fechar": "close",
        }.get(action)
        if canonical_action is None:
            return
        if not admin_role_allows(self.settings.admin_role, canonical_action):
            self.repository.audit(
                "unauthorized_admin_command",
                sender_phone,
                {"action": action, "reason": "insufficient_role"},
            )
            return
        result = self.admin_commands.execute(
            canonical_action,
            operator=sender_phone,
            channel="whatsapp",
            phone=target,
        )
        await self._send_phone(sender_phone, result["message"], kind="admin")

    async def _prepare_input(
        self,
        incoming: IncomingMessage,
        *,
        caption_author: str = "cliente",
    ) -> tuple[str, str | None]:
        if incoming.kind in {"text", "button", "list"}:
            return (incoming.text or "").strip(), None
        if incoming.kind == "audio":
            if self.media is None:
                raise OpenAIMediaError("Serviço de transcrição não configurado")
            content, mime_type = await self.zapi.download_media(incoming.media_url)
            return await self.media.transcribe(content, mime_type), None
        if incoming.kind == "image":
            if self.media is None:
                raise OpenAIMediaError("Serviço de visão não configurado")
            content, mime_type = await self.zapi.download_media(incoming.media_url)
            if caption_author == "cliente":
                description = await self.media.describe_image(content, mime_type, incoming.caption)
            else:
                description = await self.media.describe_image(
                    content,
                    mime_type,
                    incoming.caption,
                    caption_author=caption_author,
                )
            return (incoming.caption or "").strip(), description
        return "", None

    async def _send_customer(
        self,
        incoming: IncomingMessage,
        text: str,
        image_urls: list[str] | None = None,
    ) -> None:
        text = _remove_sent_image_urls(text, image_urls)
        send_started_at = utc_now()
        if not self.repository.outbound_message_exists(
            incoming.phone,
            kind="text",
            text=None,
            reply_to=incoming.message_id,
        ):
            notice = None
            if _office_recess() and not self.repository.sent_notice(incoming.phone, "office_recess_2026"):
                notice = "office_recess_2026"
                if "04/01/2027" not in text or "motoboy" not in text:
                    text = f"{RECESS_NOTICE}\n\n{text}"
            await self._send_phone(incoming.phone, text, reply_to=incoming.message_id, notice=notice)
        for index, image_url in enumerate(image_urls or []):
            normalized_url = image_url
            if self.photo_normalizer is not None:
                normalized_url = await self.photo_normalizer.normalize(image_url)
            if normalized_url is None:
                continue
            for payload in self.repository.inbound_payloads_after(
                incoming.phone, incoming.event_id, send_started_at
            ):
                newer = normalize_received_callback(payload)
                if (
                    not newer.from_me
                    and not (newer.is_group or newer.is_newsletter or newer.is_status_reply)
                    and newer.message_id != incoming.message_id
                    and _is_seller_handoff_request(newer.text or newer.caption or "")
                ):
                    return
            await self._send_image(
                incoming.phone,
                normalized_url,
                reply_to=incoming.message_id if index == 0 else None,
                source_message_id=incoming.message_id,
            )

    async def _send_image(
        self,
        phone: str,
        image_url: str,
        reply_to: str | None = None,
        source_message_id: str | None = None,
    ) -> None:
        content_digest = hashlib.sha256(image_url.encode("utf-8")).hexdigest()
        if (source_message_id or reply_to) and self.repository.outbound_message_exists(
            phone,
            kind="image",
            text="",
            reply_to=reply_to or source_message_id or "",
            source_message_id=source_message_id,
            content_digest=content_digest,
        ):
            return
        provider_id: str | None = None
        try:
            result = await self.zapi.send_image(phone, image_url, reply_to=reply_to)
            if not result.sent and not result.suppressed:
                raise ZapiError("Z-API não confirmou o envio da imagem")
            provider_id = result.provider_message_id
            if result.suppressed:
                self.repository.audit(
                    "outbound_suppressed",
                    phone,
                    {"mode": self.settings.outbound_mode, "kind": "image"},
                )
        except ZapiError as exc:
            self.repository.audit(
                "outbound_error",
                phone,
                {"error": str(exc)[:500], "status": exc.status_code, "kind": "image"},
            )
            raise
        self.repository.add_message(
            normalize_phone(phone),
            direction="outbound",
            kind="image",
            text="",
            provider_message_id=provider_id,
            raw={
                "suppressed": result.suppressed,
                "kind": "image",
                "reply_to": reply_to,
                "source_message_id": source_message_id or reply_to,
                "content_digest": content_digest,
            },
        )

    async def _send_phone(
        self,
        phone: str,
        text: str,
        reply_to: str | None = None,
        kind: str = "text",
        notice: str | None = None,
    ) -> SendResult:
        result = SendResult(sent=False)
        provider_id: str | None = None
        try:
            result = await self.zapi.send_text(phone, text, reply_to=reply_to)
            if not result.sent and not result.suppressed:
                raise ZapiError("Z-API não confirmou o envio da mensagem")
            provider_id = result.provider_message_id
            if result.suppressed:
                self.repository.audit("outbound_suppressed", phone, {"mode": self.settings.outbound_mode})
        except ZapiError as exc:
            self.repository.audit("outbound_error", phone, {"error": str(exc)[:500], "status": exc.status_code})
            raise
        self.repository.add_message(
            normalize_phone(phone),
            direction="outbound",
            kind=kind,
            text=text,
            provider_message_id=provider_id,
            raw={"suppressed": result.suppressed, "reply_to": reply_to, "notice": notice},
        )
        return result

    async def send_admin_reply(self, phone: str, text: str) -> SendResult:
        """Send and persist one human-approved recovery reply."""
        return await self._send_phone(phone, text, kind="admin_recovery")

    async def _notify_admins(
        self,
        customer_phone: str,
        reason: str,
        context: str,
        *,
        chat_name: str | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> None:
        admins = self.settings.admin_phone_set
        if not admins:
            self.repository.audit("handoff_without_admin", customer_phone, {"reason": reason})
            return
        message = _build_handoff_message(
            customer_phone,
            reason,
            context,
            chat_name=chat_name,
            history=history,
        )
        for admin in admins:
            if admin != customer_phone:
                try:
                    await self._send_phone(admin, message, kind="handoff")
                except ZapiError as exc:
                    self.repository.audit(
                        "handoff_notification_error",
                        customer_phone,
                        {"error_type": type(exc).__name__},
                    )

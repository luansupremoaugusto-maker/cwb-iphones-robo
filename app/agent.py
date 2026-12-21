from __future__ import annotations

import json
import math
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from agents import Agent, ModelSettings, Runner, function_tool, set_default_openai_key
from agents.tracing import set_tracing_disabled

from app.adapters.catalog_cache import (
    _MODEL_PATTERN,
    _catalog_score,
    _catalog_family,
    _catalog_families,
    _closed_iphone_model_range,
    _is_available_item,
    _is_accessory_catalog_query,
    _is_device_item,
    _is_sealed_accessory_item,
    _matches_requested_apple_watch_model,
    _matches_requested_model,
    _model_key,
    _requested_apple_watch_model_keys,
    _requested_battery_health,
    _requested_catalog_price_cents,
    _requested_ipad_model_keys,
    _requested_iphone_model_floor,
    _COMMON_CATALOG_COLOR_NAMES,
    _requested_iphone_model_keys,
    _requested_photo_condition,
)
from app.adapters.mercado_phone import InventoryCache
from app.adapters.mercado_phone_files import MAX_PRODUCT_PHOTOS
from app.capacity import sort_capacity_variants
from app.config import Settings
from app.faq import FAQStore
from app.installments import (
    format_brl,
    format_installment_rates,
    format_installment_result,
    format_installment_table,
    simulate_installment,
    simulate_installment_balance,
    simulate_installment_table_with_entry,
    simulate_installment_with_entry,
)
from app.llm_usage import agent_run_usage, record_llm_usage_safely
from app.safety import protect_customer_decision
from app.schemas import AgentDecision, InventoryItem, TurnInterpretation
from app.trade_in import (
    CONDITION_HANDOFF_REASON,
    CONDITION_HANDOFF_REPLY,
    DOWNGRADE_EVALUATION_REPLY,
    DOWNGRADE_MODEL_QUESTION,
    NON_APPLE_TRADE_IN_REPLY,
    TRADE_IN_BRAND_POLICY_REPLY,
    PARTS_BUYBACK_REPLY,
    PURCHASE_WITHOUT_TRADE_IN_REPLY,
    TRADE_IN_FORM,
    TRADE_IN_NEGOTIATION_REPLY,
    TRADE_IN_REASON,
    is_trade_in_negotiation,
    is_completed_trade_in_form,
    is_unlabeled_trade_in_form_response,
    is_trade_in_partial_device_profile,
    is_trade_in_requested_value_response,
    is_downgrade_request,
    is_box_inclusion_question,
    is_offered_iphone_value_followup,
    is_pending_trade_in_evaluation_followup,
    is_pending_trade_in_form_send_request,
    is_trade_in_context_request,
    is_trade_in_request,
    has_explicit_trade_in_cue,
    is_upgrade_buyback_price_request,
    is_photo_offer_confirmation,
    is_parts_buyback_request,
    is_non_apple_trade_in_request,
    is_trade_in_brand_policy_question,
    trade_in_catalog_target,
    is_catalog_purchase_advice_request,
    catalog_price_recall_amount,
    trade_in_em_andamento,
    is_contextual_generic_device_purchase_request,
    is_purchase_without_trade_in_request,
)


STORE_TIMEZONE = "America/Sao_Paulo"
TECHNICAL_ASSISTANCE_REPLY = (
    "A assistência técnica, incluindo troca de bateria, tela e outros reparos, "
    "é tratada por um atendente. Vou encaminhar sua mensagem para ele confirmar "
    "valores e disponibilidade."
)
TECHNICAL_ASSISTANCE_REASON = "Solicitação de assistência técnica ou reparo"
DEVICE_REPAIR_HISTORY_REASON = "Confirmação do histórico de reparos do aparelho"
_DEVICE_REPAIR_HISTORY_QUESTION = re.compile(
    r"\b(?:passou\s+por|teve)\s+(?:(?:algum|alguma)\s+)?"
    r"(?:conserto|reparo|manutencao)\s*\?"
)
CATALOG_BUYER_DETAILS_REPLY = (
    "Vou encaminhar suas dúvidas sobre esse aparelho para um atendente confirmar "
    "essas informações com você."
)
CATALOG_BUYER_DETAILS_REASON = "Dúvidas sobre detalhes de um aparelho disponível"
PRODUCT_PHOTO_HANDOFF_REASON = "Atendente deve confirmar as fotos do produto selecionado"
CATALOG_PRICE_NEGOTIATION_REPLY = (
    "Vou encaminhar sua pergunta sobre o valor desse aparelho para um atendente "
    "confirmar essa negociação com você."
)
CATALOG_PRICE_NEGOTIATION_REASON = "Negociação de preço de aparelho disponível"
CATALOG_BUDGET_OBJECTION_REPLY = (
    "Entendo 😊 Se quiser, me diga qual faixa de valor cabe no seu orçamento "
    "que procuro opções mais em conta."
)
CATALOG_BUYER_INTEREST_CLARIFICATION_REPLY = (
    "Que bom 😊 Qual modelo dos anúncios chamou sua atenção? Pode me dizer o "
    "modelo ou enviar a foto para eu conferir o estoque e o preço certinho."
)
DELIVERY_FEE_HANDOFF_REPLY = (
    "Vou encaminhar sua mensagem para um atendente confirmar a taxa e o prazo de entrega. "
    "Para entregas, aceitamos somente Pix antecipado."
)
DELIVERY_FEE_HANDOFF_REASON = "Taxa e prazo de entrega precisam ser cotados com um atendente"
CASE_ACCESSORY_REPLY = (
    "Sim 😊 Conseguimos capinhas, películas e protetores de câmera por R$ 10,00 cada."
)
WEEKDAY_LABELS = (
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
)


from app.agent_rules.text import _normalize, standalone_greeting

_IMPLICIT_DEVICE_BUYBACK_PRICE_RE = re.compile(
    r"\bquanto\s+(?:dari\w*|pagari\w*|pegari\w*)\s+"
    r"(?:em|no|na|num|numa|por|pelo|pela)\s+"
    r"(?:(?:um|uma|o|a)\s+)?(?:iphone\s*)?1[0-8]\b",
    re.IGNORECASE,
)


def _is_warranty_request(text: str) -> bool:
    normalized = _normalize(text)
    return bool(normalized and "garantia" in normalized)


def _is_technical_assistance_request(text: str) -> bool:
    normalized = _normalize(text)
    if not normalized:
        return False
    if re.search(r"\bassistencia\s+tecnica\b", normalized):
        return True

    component = r"(?:bateria|tela|display|vidro|conector|camera|carcaca|microfone|alto\s+falante)"
    action = r"(?:troca\w*|substitu\w*|consert\w*|repar\w*|manuten\w*|arrum\w*)"
    damaged = r"(?:quebrad\w*|trincad\w*|danificad\w*|defeit\w*)"
    device = r"(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular|aparelho|smartphone|telefone)"
    repair_action = r"(?:consert\w*|repar\w*|manuten\w*|arrum\w*)"
    return bool(
        re.search(rf"\b{action}\b.{{0,35}}\b{component}\b", normalized)
        or re.search(rf"\b{component}\b.{{0,35}}\b{action}\b", normalized)
        or re.search(rf"\b{component}\b.{{0,35}}\b{damaged}\b", normalized)
        or re.search(rf"\b{repair_action}\b.{{0,35}}\b{device}\b", normalized)
        or re.search(rf"\b{device}\b.{{0,35}}\b{repair_action}\b", normalized)
    )


SEALED_PHOTO_REPLY = (
    "Os aparelhos novos lacrados são vendidos por encomenda, então não temos "
    "fotos do produto cadastradas no sistema."
)


PAYMENT_LINK_REPLY = (
    "Não aceitamos mais link de pagamento nem pagamento por cartão de crédito online. "
    "Aceitamos PIX, dinheiro, cartão de débito e cartão de crédito na máquina física. "
    "O cartão de crédito pode ser parcelado em até 18 vezes."
)


PAYMENT_METHODS_REPLY = (
    "Sim 😊 Aceitamos PIX, dinheiro, cartão de débito e cartão de crédito. "
    "PIX, dinheiro e cartão de débito têm pagamento integral à vista, sem taxas. "
    "O cartão de crédito pode ser parcelado em até 18 vezes na máquina física, com juros da máquina "
    "variáveis conforme o valor passado no cartão e a quantidade de parcelas."
)


PAYMENT_ONLY_CREDIT_REPLY = (
    "Sim. A única forma de parcelamento é no cartão de crédito, em até 18 vezes "
    "na máquina física. PIX, dinheiro e cartão de débito são pagamentos à vista, "
    "sem taxas; no crédito parcelado há juros da máquina, variáveis conforme o valor "
    "passado no cartão e a quantidade de parcelas. Não parcelamos no boleto ou no PIX."
)


BOLETO_INSTALLMENT_REPLY = (
    "Não parcelamos no boleto. O parcelamento é somente no cartão de crédito, "
    "em até 18 vezes na máquina física."
)


_SHORT_IPHONE_MODEL_SELECTION_RE = re.compile(
    r"^iphone\s+\d{1,2}(?:\s+(?:pro\s+max|pro|max|plus|mini|air|e))?"
    r"(?:\s+\d{2,4}\s*gb)?\s*[?!.]*$",
    re.IGNORECASE,
)


_BARE_MODEL_CATALOG_FOLLOWUP_RE = re.compile(
    r"^e\s+(?:o|a|um|uma|no|na|do|da|dos|das)?\s*(?:iphone\s*)?\d{1,2}"
    r"(?:\s+(?:pro\s+max|pro|max|plus|mini|air))?"
    r"(?:[, ]+(?:meu\s+amigo|minha\s+amiga))?\s*[?!.,]*$",
    re.IGNORECASE,
)
_BARE_VARIANT_CATALOG_FOLLOWUP_RE = re.compile(
    r"^(?:iphone\s*)?\d{1,2}\s+(?:pro\s+max|pro|max|plus|mini|air)\s*[?!.,]*$",
    re.IGNORECASE,
)


_BARE_MODEL_SELECTION_REPLY_RE = re.compile(
    r"^(?:iphone\s*)?(?P<number>\d{1,2})"
    r"(?:\s*(?P<e>e)|\s+(?P<variant>pro\s+max|pro|max|plus|mini|air))?[?!.,]*$",
    re.IGNORECASE,
)


_CATALOG_BUYER_INTEREST_RE = re.compile(
    r"\bgostaria de saber informacoes sobre (?:esse|este) (?:celular|aparelho)(?: aqui)?$"
    r"|\b(?:fiquei|estou|to|tô)\s+interessad[oa]\b"
    r"|\bme\s+interessei\s+(?:no|na|em|nesse|nessa|neste|nesta)\b"
    r"|\bteria\s+interesse\s+(?:nesse|nessa|neste|nesta)\b"
    r"|\btenho\s+(?:o\s+)?interesse\s+(?:no|na|em|nesse|nessa|neste|nesta)\b",
    re.IGNORECASE,
)
_CATALOG_BUYER_INTEREST_NEGATION_RE = re.compile(
    r"\b(?:nao|nunca)\s+(?:fiquei|estou|to|tô|teria|me\s+interessei|"
    r"tenho\s+(?:o\s+)?interesse)\b",
    re.IGNORECASE,
)
_CATALOG_BUYER_TRADE_IN_SIGNAL_RE = re.compile(
    r"\b(?:troca|trocar|troco|vender|avaliar|avaliacao|"
    r"parte\s+do\s+pagamento)\b",
    re.IGNORECASE,
)


_CATALOG_BATTERY_UNIT_SELECTION_RE = re.compile(
    r"^\s*(?:(?:quero|queria|vou\s+querer|prefiro|escolho|escolheria|"
    r"fico\s+com|vou\s+ficar\s+com)\s+)?"
    r"(?:(?:a|o|uma|um|essa|esse|esta|este)\s+)?(?:de\s+)?"
    r"(?P<health>\d{1,3}(?:[.,]\d+)?)\s*(?:%|por\s+cento)?"
    r"(?:\s+(?:(?:a|de)\s+)?saude(?:\s+da)?\s+bateria)?[.!?]*\s*$",
    re.IGNORECASE,
)


def _is_screen_size_question(text: str) -> bool:
    normalized = _normalize(text)
    return bool(
        re.search(r"\btela\b", normalized)
        and re.search(r"\b(?:polegadas?|tamanho da tela)\b", normalized)
    )


def _iphone_models_without_screen_size(text: str) -> tuple[tuple[int | str, str], ...]:
    return _requested_iphone_model_keys(
        re.sub(r"\b\d+(?:[.,]\d+)?\s*polegadas?\b", " ", _normalize(text))
    )


from app.agent_rules.product_requests import (
    _RequestedModelKey,
    _RequestedModelScope,
    _SEMINOVO_TRADE_IN_CATALOG_TARGET_RE,
    _availability_catalog_query,
    _combined_iphone_17_catalog_request,
    _has_explicit_sealed_condition,
    _has_iphone_17_pro_comparison_request,
    _has_new_condition_reference,
    _has_product_reference,
    _has_sealed_reference,
    _has_seminovo_reference,
    _is_broad_iphone_17_catalog_request,
    _is_case_accessory_request,
    _is_explicit_catalog_price_request,
    _is_independent_payment_methods_request,
    _is_iphone_17_catalog_list_request,
    _is_neutral_encomenda_availability,
    _is_product_availability_request,
    _is_seminovo_exclusion,
    _is_unresolved_iphone_model_selection,
    _requested_capacity_keys,
    _requested_catalog_colors,
    _requested_model_segments,
    _unanswered_iphone_17_catalog_request,
    _without_installment_count_list,
)
from app.agent_rules.catalog_conversation import (
    _CATALOG_ACKNOWLEDGEMENT_RE,
    _CATALOG_ALTERNATIVE_SEARCH_ACK_RE,
    _CATALOG_BUDGET_OBJECTION_RE,
    _CATALOG_CONTEXT_ACKNOWLEDGEMENT_RE,
    _CATALOG_PRICE_DISCOUNT_RE,
    _CATALOG_PRICE_NEGOTIATION_AMOUNT_RE,
    _CATALOG_PRICE_NEGOTIATION_VERB_RE,
    _SEMINOVO_PRICE_CONFIRMATION_RE,
    _catalog_offer_model_markers,
    _has_recent_catalog_offer,
    _has_recent_catalog_product_context,
    _has_recent_catalog_sale_context,
    _is_catalog_budget_objection,
    _is_catalog_buyer_details_question,
    _is_catalog_delivery_timing_decline,
    _is_catalog_price_negotiation,
    _is_catalog_purchase_advice_question,
    _is_short_confirmation_of_catalog_alternative_offer,
    _known_seminovo_price_confirmation_query,
)
from app.agent_rules.product_context import (
    _battery_detail_context_query,
    _catalog_price_unit_selection_query,
    _customer_product_request_context_query,
    _iphone_variant_selection,
    _pending_iphone_variant_catalog_context,
    _pending_iphone_variant_price_context,
    _product_context_query,
    _strip_unavailable_catalog_claims,
)
from app.agent_rules.photo_context import (
    _active_photo_price_request,
    _has_photo_request_in_history,
    _is_photo_context_followup,
    _photo_alternative_models_context,
    _photo_price_selector_context,
    _recent_photographed_product,
)
from app.agent_handlers.trade_in import (
    TradeInHandlers,
    _ensure_trade_in_form_before_handoff,
    _has_explicit_trade_in_context,
    _is_device_condition_question,
    _looks_like_trade_in_handoff,
)
from app.agent_ai import (
    AGENT_INSTRUCTIONS,
    CustomerAI,
    build_customer_agent,
)
from app.turn_interpreter import (
    TURN_INTERPRETER_INSTRUCTIONS,
    TurnInterpreter,
    _is_grouped_photo_installment_request,
    _is_photo_installment_simulation_request,
    _is_same_entry_quote_correction,
    _is_trade_in_catalog_conflict,
    _should_use_early_photo_installment_interpreter,
    _should_use_turn_interpreter,
    build_turn_interpreter,
)


class AgentService(CustomerAI, TurnInterpreter, TradeInHandlers):
    def __init__(
        self,
        cache: InventoryCache,
        faq: FAQStore,
        settings: Settings,
        offline: bool = False,
        usage_recorder: Callable[..., Any] | None = None,
    ):
        self.cache = cache
        self.faq = faq
        self.settings = settings
        self.offline = offline
        self.usage_recorder = usage_recorder
        if not offline and settings.openai_api_key:
            set_default_openai_key(settings.openai_api_key, use_for_tracing=False)
            set_tracing_disabled(True)
        self.agent = None if offline else build_customer_agent(cache, faq, settings)
        self.turn_interpreter = (
            build_turn_interpreter(settings)
            if not offline and settings.openai_api_key
            else None
        )

    @staticmethod
    def _sanitize_image_urls(
        decision: AgentDecision,
        approved_urls: set[str] | None = None,
    ) -> AgentDecision:
        urls = [
            url
            for url in decision.image_urls
            if isinstance(url, str) and re.match(r"^https://", url, flags=re.IGNORECASE)
            and (approved_urls is None or url in approved_urls)
        ][:MAX_PRODUCT_PHOTOS]
        return decision.model_copy(update={"image_urls": urls})

    def _approved_catalog_photo_urls(self) -> set[str]:
        getter = getattr(self.cache, "approved_photo_urls", None)
        if not callable(getter):
            return set()
        return set(getter())

    async def respond(
        self,
        text: str,
        history: list[dict[str, str]] | None = None,
        image_description: str | None = None,
    ) -> AgentDecision:
        recess = _office_recess()
        if recess and not image_description and re.fullmatch(
            r"(?:quero|pode|gostaria de) registrar (?:o )?meu interesse[?!. ]*", _normalize(text)
        ):
            return AgentDecision(
                reply="Vou encaminhar seu interesse à equipe, sem reserva nem garantia de preço ou estoque. "
                "Para uma visita a partir de 04/01 às 9h, informe o dia e horário de preferência.",
                handoff=True, handoff_reason="Registrar interesse sem reserva", confidence="high",
            )
        if recess and not image_description and re.fullmatch(
            r"(?:quero|gostaria de) (?:comprar agora|fechar a compra)[?!. ]*", _normalize(text)
        ):
            return AgentDecision(
                reply="Seguimos vendendo pelo WhatsApp! Para entrega por motoboy, aceitamos somente Pix "
                "antecipado. Qual é seu bairro ou CEP para confirmarmos taxa e prazo?",
                confidence="high",
            )
        if recess and not image_description and re.fullmatch(
            r"(?:quando (?:voces )?(?:voltam?|retornam?|reabrem?)(?: o atendimento presencial)?|"
            r"(?:voces )?(?:estao )?em recesso|"
            r"(?:queria|quero|posso) ver (?:o )?aparelho pessoalmente)[?!. ]*",
            _normalize(text),
        ):
            return AgentDecision(reply=_recess_reply(), confidence="high")
        decision = await self._respond(text, history, image_description)
        reply = decision.reply
        if re.search(r"\b18\s*x\b|\b18 vezes\b|\bmaquina fisica\b", _normalize(reply)):
            if recess and "04/01" not in reply and reply != self.faq.get("pagamento"):
                reply = "Atendimento presencial a partir de 04/01/2027 às 9h.\n\n" + reply
            if "presencialmente" not in reply.lower():
                reply += "\n\nCartão e parcelamento somente presencialmente no escritório."
            if "somente pix" not in reply.lower() and "exclusivamente por pix" not in reply.lower():
                reply += " " + DELIVERY_PIX
        return decision.model_copy(update={"reply": reply})

    async def _respond(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        image_description: str | None,
    ) -> AgentDecision:
        from app.agent_router import route_response

        return await route_response(self, text, history, image_description)

    async def _try_installment_rate_question(
        self,
        text: str,
        history: list[dict[str, str]] | None = None,
        *,
        image_description: str | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_installment_rate_question as _agent_handler,
        )
        return await _agent_handler(self, text, history, image_description=image_description)

    async def _try_generic_installment_count_question(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        *,
        image_description: str | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_generic_installment_count_question as _agent_handler,
        )
        return await _agent_handler(self, text, history, image_description=image_description)

    async def _try_rate_model_followup(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_rate_model_followup as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_model_installment_followup(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_model_installment_followup as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_installment_offer_confirmation(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_installment_offer_confirmation as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_installment_unit_selection(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_installment_unit_selection as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_payment_link(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_payment_link as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    def _try_boleto_installment(self, text: str) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_boleto_installment as _agent_handler,
        )
        return _agent_handler(self, text)

    def _try_payment_methods(self, text: str) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_payment_methods as _agent_handler,
        )
        return _agent_handler(self, text)

    def _try_sealed_order_payment(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_sealed_order_payment as _agent_handler,
        )
        return _agent_handler(self, text, history)

    async def _try_combined_catalog_payment_methods(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_combined_catalog_payment_methods as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_combined_warranty_payment(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_combined_warranty_payment as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    def _try_price_policy(self, text: str) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_price_policy as _agent_handler,
        )
        return _agent_handler(self, text)

    def _try_cash_price_followup(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_cash_price_followup as _agent_handler,
        )
        return _agent_handler(self, text, history)

    def _append_delivery_or_pickup_info(self, reply: str, text: str) -> str:
        from app.agent_handlers.store import (
            _append_delivery_or_pickup_info as _agent_handler,
        )
        return _agent_handler(self, reply, text)

    def _try_delivery_payment(
        self,
        text: str,
        history: list[dict[str, str]] | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.store import (
            _try_delivery_payment as _agent_handler,
        )
        return _agent_handler(self, text, history)

    def _try_delivery_or_pickup(
        self,
        text: str,
        history: list[dict[str, str]] | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.store import (
            _try_delivery_or_pickup as _agent_handler,
        )
        return _agent_handler(self, text, history)

    async def _try_available_products(self, text: str) -> AgentDecision | None:
        from app.agent_handlers.catalog import (
            _try_available_products as _agent_handler,
        )
        return await _agent_handler(self, text)

    def _try_case_accessory_information(self, text: str) -> AgentDecision | None:
        from app.agent_handlers.catalog import (
            _try_case_accessory_information as _agent_handler,
        )
        return _agent_handler(self, text)

    async def _try_accessory_inclusion_information(
        self,
        text: str,
        history: list[dict[str, str]] | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.catalog import (
            _try_accessory_inclusion_information as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_battery_detail(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.catalog import (
            _try_battery_detail as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_catalog_product_reference(
        self,
        text: str,
        *,
        image_description: str | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.catalog import (
            _try_catalog_product_reference as _agent_handler,
        )
        return await _agent_handler(self, text, image_description=image_description)

    async def _try_unavailable_lacrado_alternative(
        self,
        query: str,
        *,
        requested_budget: float | None = None,
        condition_query: str | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.catalog import (
            _try_unavailable_lacrado_alternative as _agent_handler,
        )
        return await _agent_handler(
            self,
            query,
            requested_budget=requested_budget,
            condition_query=condition_query,
        )


    async def _try_unavailable_seminew_alternative(
        self,
        query: str,
        *,
        requested_label: str | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.catalog import (
            _try_unavailable_seminew_alternative as _agent_handler,
        )
        return await _agent_handler(self, query, requested_label=requested_label)

    async def _try_catalog_price_recall(self, text: str) -> AgentDecision | None:
        from app.agent_handlers.catalog import (
            _try_catalog_price_recall as _agent_handler,
        )
        return await _agent_handler(self, text)

    async def _try_known_seminovo_price_confirmation(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        query = _known_seminovo_price_confirmation_query(text, history)
        requested_prices = _photo_price_selectors(text or "")
        if query is None or len(requested_prices) != 1:
            return None

        family = _catalog_family(query)
        model_markers = _catalog_offer_model_markers(query)
        has_specific_model = (
            family == "iphone"
            and len(_requested_iphone_model_keys(query)) == 1
        ) or any(re.search(r"\d", marker) for marker in model_markers)
        if not has_specific_model:
            return None

        try:
            candidates = await self.cache.search(query, limit=300)
        except Exception:
            return None

        price_matches = []
        for item in candidates:
            if (
                not _is_device_item(item)
                or not _matches_requested_model(query, item)
            ):
                continue
            item_name = _normalize(str(getattr(item, "name", "") or ""))
            if any(
                not re.search(rf"\b{re.escape(marker)}\b", item_name)
                for marker in model_markers
            ):
                continue
            try:
                price_cents = round(float(getattr(item, "price_brl", None)) * 100)
            except (TypeError, ValueError):
                continue
            if price_cents == requested_prices[0]:
                price_matches.append(item)

        if len(price_matches) != 1:
            return None

        item = price_matches[0]
        item_condition = _normalize(
            f"{getattr(item, 'name', '')} {getattr(item, 'condition', '')}"
        )
        if (
            not _is_available_item(item)
            or _is_sealed_item(item)
            or not _has_seminovo_reference(item_condition)
        ):
            return None

        reference = str(getattr(item, "external_id", "") or "")
        return AgentDecision(
            reply="Isso 😊 Esse valor corresponde à opção seminova disponível que te informei.",
            product_references=[reference] if reference else [],
            confidence="high",
        )

    async def _try_product_availability(
        self,
        text: str,
        history: list[dict[str, str]] | None = None,
        *,
        image_description: str | None = None,
        allow_buyer_interest_with_image: bool = False,
        report_unavailable_models: bool = False,
        offer_other_models: bool = True,
    ) -> AgentDecision | None:
        from app.agent_handlers.catalog import (
            _try_product_availability as _agent_handler,
        )
        return await _agent_handler(
            self,
            text,
            history,
            image_description=image_description,
            allow_buyer_interest_with_image=allow_buyer_interest_with_image,
            report_unavailable_models=report_unavailable_models,
            offer_other_models=offer_other_models,
        )

    def _try_current_day_information(self, text: str) -> AgentDecision | None:
        from app.agent_handlers.store import (
            _try_current_day_information as _agent_handler,
        )
        return _agent_handler(self, text)

    def _try_store_hours(self, text: str) -> AgentDecision | None:
        from app.agent_handlers.store import (
            _try_store_hours as _agent_handler,
        )
        return _agent_handler(self, text)

    def _try_store_condition_policy_question(
        self,
        text: str,
    ) -> AgentDecision | None:
        from app.agent_handlers.store import (
            _try_store_condition_policy_question as _agent_handler,
        )
        return _agent_handler(self, text)

    def _try_visit_scheduling(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.store import (
            _try_visit_scheduling as _agent_handler,
        )
        return _agent_handler(self, text, history)

    def _try_physical_store(self, text: str) -> AgentDecision | None:
        from app.agent_handlers.store import (
            _try_physical_store as _agent_handler,
        )
        return _agent_handler(self, text)

    async def _try_warranty(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.store import (
            _try_warranty as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_product_photos(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        *,
        image_description: str | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.photos import (
            _try_product_photos as _agent_handler,
        )
        return await _agent_handler(self, text, history, image_description=image_description)

    async def _try_combined_catalog_installment(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        *,
        image_description: str | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_combined_catalog_installment as _agent_handler,
        )
        return await _agent_handler(self, text, history, image_description=image_description)

    async def _try_multi_model_installment_tables(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_multi_model_installment_tables as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_both_unit_installment_tables(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        result: dict[str, Any],
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_both_unit_installment_tables as _agent_handler,
        )
        return await _agent_handler(self, text, history, result)

    async def _try_quoted_iphone_installments(
        self, text: str, history: list[dict[str, str]] | None
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import _try_quoted_iphone_installments as _agent_handler

        return await _agent_handler(self, text, history)

    async def _try_specific_installment(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_specific_installment as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_ambiguous_condition_installment_tables(
        self,
        query: str,
        result: dict[str, Any],
    ) -> AgentDecision | None:
        """Simulate both confirmed conditions when only condition is ambiguous."""
        from app.agent_handlers.payments import (
            _try_ambiguous_condition_installment_tables as _agent_handler,
        )
        return await _agent_handler(self, query, result)

    async def _try_full_installment_table(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        *,
        image_description: str | None = None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_full_installment_table as _agent_handler,
        )
        return await _agent_handler(self, text, history, image_description=image_description)

    async def _try_entry_installment(
        self,
        text: str,
        history: list[dict[str, str]] | None,
    ) -> AgentDecision | None:
        from app.agent_handlers.payments import (
            _try_entry_installment as _agent_handler,
        )
        return await _agent_handler(self, text, history)

    async def _try_photo_installment_simulation(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        *,
        image_description: str | None = None,
    ) -> AgentDecision | None:
        if not _is_photo_installment_simulation_request(text):
            return None

        decision = await self._try_specific_installment(text, history)
        if decision is None:
            decision = await self._try_full_installment_table(
                text,
                history,
                image_description=image_description,
            )
        return decision

    async def _offline_response(
        self,
        text: str,
        history: list[dict[str, str]] | None = None,
        image_description: str | None = None,
    ) -> AgentDecision:
        combined = " ".join(part for part in [text, image_description] if part).strip()
        normalized = _normalize(combined)
        if any(word in normalized for word in ("atendente", "humano", "pessoa", "reclamacao")):
            return AgentDecision(
                reply="Vou encaminhar você para um atendente. Só um momento, por favor.",
                handoff=True,
                handoff_reason="Pedido explícito de atendimento humano",
                confidence="high",
            )
        query = _installment_context_query(
            combined,
            history,
            strip_assistant_constraints=True,
        )
        items = await self.cache.search(query, limit=3) if query else []
        if not items:
            return AgentDecision(
                reply="Não localizei esse produto no catálogo. Pode me informar o modelo, capacidade ou cor?",
                confidence="low",
            )
        lines = []
        for item in items:
            if item.price_brl is None:
                price = "preço a confirmar"
            else:
                price = format_brl(float(item.price_brl))
            availability = item.availability or ("Disponível" if (item.quantity or 0) > 0 else "Indisponível")
            condition = f" ({item.condition})" if item.condition else ""
            details: list[str] = []
            color = getattr(item, "color", None) or item.colors
            if color:
                details.append(f"cor: {color}")
            battery = getattr(item, "battery_health", None)
            details.append(
                f"saúde da bateria: {_format_battery(battery) if battery is not None else 'não informada no cadastro'}"
            )
            suffix = f" — {' — '.join(details)}" if details else ""
            lines.append(f"• {item.name}{condition} — {price} — {availability}{suffix}")
        return AgentDecision(reply="Encontrei estas opções:\n" + "\n".join(lines), confidence="medium")


from .agent_rules.catalog_intents import (
    _capacity_key,
    _capacity_list_no_match_reply,
    _catalog_color_correction_scope,
    _catalog_color_key,
    _catalog_color_map,
    _confirmed_catalog_price,
    _current_catalog_color,
    _current_catalog_context,
    _explicit_image_availability_query,
    _extract_catalog_product_id,
    _has_pronta_entrega_reference,
    _has_requested_catalog_color,
    _is_accessory_catalog_request,
    _is_accessory_inclusion_question,
    _is_original_box_question,
    _is_affirmative_first_iphone_statement,
    _is_all_iphone_line_request,
    _is_available_list_request,
    _is_battery_detail_request,
    _is_broad_airpods_request,
    _is_catalog_availability_confirmation,
    _is_catalog_color_either_or_request,
    _is_catalog_color_list_request,
    _is_catalog_followup,
    _is_catalog_price_followup,
    _is_cheapest_catalog_request,
    _is_contextual_pronta_entrega_followup,
    _is_generic_iphone_list_request,
    _is_image_history_entry,
    _is_ipad_model_alternative_price_followup,
    _is_new_model_list_request,
    _is_other_color_request,
    _is_pronta_entrega_only_request,
    _is_sealed_catalog_list_request,
    _is_sealed_iphone_list_request,
    _is_variant_catalog_list_request,
    _item_matches_catalog_colors,
    _latest_catalog_color_request,
    _requested_capacity_key,
    _requested_model_attribute_scopes,
    _seminovo_trade_in_catalog_target_query,
    _strip_catalog_color_references,
    _trailing_model_capacity_scope,
    _visual_catalog_search_query,
    _visual_iphone_model_keys,
    _visual_iphone_model_segments,
)

from .agent_rules.photos import (
    _has_explicit_photo_device_reference,
    _is_broad_promotion_photo_request,
    _is_explicit_photo_request,
    _is_made_to_order_sealed_item,
    _is_photo_request,
    _is_photo_retry_request,
    _is_sealed_item,
    _is_sealed_photo_request,
    _strip_historical_accessory_terms_from_photo_query,
)

from .agent_rules.store import (
    _appointment_context,
    _delivery_or_pickup_reply,
    _delivery_payment_reply,
    _extract_time_reference,
    _has_appointment_prompt,
    _has_catalog_condition_signal,
    _has_delivery_context,
    _has_today_visit_offer,
    _has_unanswered_reservation_request,
    _has_visit_date_reference,
    _has_visit_time_reference,
    _is_appointment_followup,
    _is_business_weekday,
    _is_current_date_request,
    _is_delivery_fee_request,
    _is_delivery_followup_request,
    _is_delivery_or_pickup_request,
    _is_delivery_payment_question,
    _is_delivery_quote_followup,
    _is_explicit_human_request,
    _is_seller_handoff_request,
    _is_handoff_confirmation,
    _is_physical_store_request,
    _is_pickup_schedule_request,
    _is_same_day_pickup_request,
    _is_reservation_request,
    _is_store_day_hours_request,
    _is_lunch_hours_request,
    _is_store_hours_request,
    _is_today_store_status_request,
    _is_tomorrow_store_status_request,
    _is_visit_request,
    _is_visit_unavailability_message,
    _latest_appointment_date_offer,
    _pickup_schedule_reply,
    _reservation_policy,
    _reservation_reply,
    _store_address,
    _store_hours,
    _store_hours_reply,
    _store_now,
    _office_recess,
    _recess_reply,
    DELIVERY_PIX,
    _today_label,
    _today_store_reply,
    _tomorrow_store_reply,
    _visit_date_for_request,
    _visit_day_reply,
    _visit_time_for_request,
)

from .agent_rules.catalog_formatting import (
    _format_available_products,
    _format_battery,
    _format_product_availability,
    _public_item,
    _sort_product_availability_items,
    _unavailable_catalog_color_header,
)

from .agent_rules.payments import (
    _bare_iphone_model_in_installment_question,
    _cash_price_quotes_from_history,
    _customer_installment_price_reference,
    _extract_budget_limit,
    _extract_customer_financed_balance,
    _extract_entry_amount,
    _extract_installment_budget,
    _extract_latest_budget_limit,
    _format_ambiguous_installment_decision,
    _has_installment_model_prompt,
    _has_installment_product_context,
    _has_installment_rate_prompt,
    _has_payment_link_installment_context,
    _has_recent_card_installment_simulation,
    _has_recent_specific_installment_selection,
    _history_installment_condition,
    _installment_context_query,
    _is_boleto_payment_request,
    _is_both_unit_installment_request,
    _is_cash_discount_question,
    _is_cash_price_question,
    _is_contextual_boleto_followup,
    _is_card_limit_objection,
    _is_credit_only_installment_question,
    _is_full_installment_request,
    _is_generic_installment_count_question,
    _is_installment_budget_options_request,
    _is_installment_fee_inclusion_question,
    _is_installment_model_followup,
    _is_installment_offer_confirmation,
    _is_installment_rate_for_referenced_price,
    _is_installment_rate_question,
    _is_short_interest_confirmation,
    _is_installment_selection_followup,
    _is_no_interest_installment_question,
    _is_monthly_pix_request,
    _is_payment_link_followup,
    _is_payment_link_request,
    _is_payment_methods_question,
    _is_price_validity_question,
    _is_rate_model_followup,
    _is_specific_installment_request,
    _last_requested_installments,
    _multi_model_installment_queries,
    _parse_brl_amount,
    _parse_budget_amount,
    _parse_entry_amount,
    _recent_installment_entry_amount,
    _requested_device_quantity,
    _requested_installment_product_keys,
    _requested_installments,
    _selected_catalog_option_context_for_installment,
    _selected_installment_offer_context,
    _selected_price_from_installment_choice,
    _strip_catalog_history_constraints,
)

from .agent_rules.context import (
    _bare_model_selection_reply,
    _catalog_battery_unit_selection_query,
    _customer_product_condition_context_query,
    _extract_bare_catalog_model_reference,
    _is_bare_model_availability_request,
    _is_bare_model_catalog_followup,
    _is_capacity_availability_followup,
    _is_catalog_buyer_interest,
    _is_catalog_model_confirmation,
    _is_product_interest_prompt,
    _is_standalone_photo_followup,
    _pending_multi_model_product_request_context,
    _photo_price_selectors,
    _product_interest_default_condition,
    _product_interest_model_context,
    _selected_catalog_row_context,
)

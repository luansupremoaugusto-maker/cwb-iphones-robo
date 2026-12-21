"""Device details stage of the ordered customer response pipeline."""

from __future__ import annotations

import re

from app.agent import (
    _DEVICE_REPAIR_HISTORY_QUESTION,
    CATALOG_BUYER_DETAILS_REASON,
    CATALOG_BUYER_DETAILS_REPLY,
    DEVICE_REPAIR_HISTORY_REASON,
    TECHNICAL_ASSISTANCE_REASON,
    TECHNICAL_ASSISTANCE_REPLY,
    _has_catalog_condition_signal,
    _has_explicit_trade_in_context,
    _has_product_reference,
    _is_affirmative_first_iphone_statement,
    _is_catalog_buyer_details_question,
    _is_catalog_delivery_timing_decline,
    _is_catalog_purchase_advice_question,
    _is_contextual_pronta_entrega_followup,
    _is_delivery_or_pickup_request,
    _is_device_condition_question,
    _is_full_installment_request,
    _is_payment_methods_question,
    _is_specific_installment_request,
    _is_store_hours_request,
    _is_technical_assistance_request,
    _is_unresolved_iphone_model_selection,
    _is_warranty_request,
    _normalize,
)
from app.safety import protect_customer_decision
from app.schemas import AgentDecision
from app.trade_in import (
    CONDITION_HANDOFF_REASON,
    CONDITION_HANDOFF_REPLY,
    TRADE_IN_FORM,
    has_explicit_trade_in_cue,
    is_non_apple_trade_in_request,
    is_purchase_without_trade_in_request,
    is_trade_in_context_request,
    trade_in_em_andamento,
)


async def route_device_details(
    self, text, history, image_description, combined_request
) -> AgentDecision | None:
    if _is_catalog_purchase_advice_question(combined_request, history):
        return protect_customer_decision(
            AgentDecision(
                reply=CATALOG_BUYER_DETAILS_REPLY,
                handoff=True,
                handoff_reason=CATALOG_BUYER_DETAILS_REASON,
                confidence="high",
            )
        )
    if (
        _is_catalog_buyer_details_question(combined_request, history)
        and not _is_store_hours_request(combined_request)
        and not _is_full_installment_request(text)
        and not _is_specific_installment_request(text)
        and not (_is_warranty_request(text) and _is_payment_methods_question(text))
        and not (
            _is_delivery_or_pickup_request(combined_request, history)
            and not _has_catalog_condition_signal(combined_request)
        )
        and not trade_in_em_andamento(history)
        and not is_trade_in_context_request(combined_request, history)
    ):
        return protect_customer_decision(
            AgentDecision(
                reply=CATALOG_BUYER_DETAILS_REPLY,
                handoff=True,
                handoff_reason=CATALOG_BUYER_DETAILS_REASON,
                confidence="high",
            )
        )
    if (
        _DEVICE_REPAIR_HISTORY_QUESTION.search(_normalize(text))
        and not trade_in_em_andamento(history)
        and not _has_explicit_trade_in_context(combined_request, history)
    ):
        battery_question = re.search(r"\bbateria\s+(?:e\s+)?original\b", _normalize(text))
        details = (
            "se esse aparelho já passou por conserto e se a bateria é original"
            if battery_question
            else "se esse aparelho já passou por conserto"
        )
        return protect_customer_decision(
            AgentDecision(
                reply=f"Vou pedir a um atendente para confirmar {details}.",
                handoff=True,
                handoff_reason=DEVICE_REPAIR_HISTORY_REASON,
                confidence="high",
            )
        )

    if (
        _is_device_condition_question(combined_request)
        and not trade_in_em_andamento(history)
        and not _has_explicit_trade_in_context(combined_request, history)
    ):
        return protect_customer_decision(
            AgentDecision(
                reply=CONDITION_HANDOFF_REPLY,
                handoff=True,
                handoff_reason=CONDITION_HANDOFF_REASON,
                confidence="high",
            )
        )
    # OCR may append catalog copy that masks a clear offer in the customer's text.
    # A combined fallback is limited to explicit buyback cues in customer text,
    # so catalog descriptions cannot create trade-in intent on their own.
    text_trade_in_context = is_trade_in_context_request(text, history)
    combined_trade_in_context = is_trade_in_context_request(combined_request, history)
    if (text_trade_in_context and not is_purchase_without_trade_in_request(text)) or (
        combined_trade_in_context
        and has_explicit_trade_in_cue(text)
        and not is_non_apple_trade_in_request(text)
        and not is_purchase_without_trade_in_request(text)
    ):
        return AgentDecision(
            reply=TRADE_IN_FORM,
            handoff=False,
            confidence="high",
        )

    if _is_technical_assistance_request(combined_request):
        return protect_customer_decision(
            AgentDecision(
                reply=TECHNICAL_ASSISTANCE_REPLY,
                handoff=True,
                handoff_reason=TECHNICAL_ASSISTANCE_REASON,
                confidence="high",
            )
        )

    if _is_unresolved_iphone_model_selection(combined_request):
        is_first_iphone = _is_affirmative_first_iphone_statement(combined_request)
        return AgentDecision(
            reply=(
                "Que legal! 😊 Como é seu primeiro iPhone, posso te ajudar a escolher. "
                "Você já tem algum modelo em mente ou quer me contar seu uso e faixa de valor?"
                if is_first_iphone
                else "Claro 😊 Qual modelo de iPhone você tem em mente? "
                "Aí consulto as opções lacradas disponíveis para você."
            ),
            confidence="high",
        )

    if (
        _is_contextual_pronta_entrega_followup(text, history)
        and not _has_product_reference(_normalize(text))
        and not re.search(
            r"\b(?:foto|imagens?|parcel\w*|entrada|sinal|cartao|pagamento|pix|"
            r"garantia|bateria|saude|cor|endereco|horario|nota\s+fiscal)\b",
            _normalize(text),
        )
    ):
        ready_stock_decision = await self._try_product_availability(
            text,
            history=history,
            image_description=image_description,
        )
        if ready_stock_decision is not None:
            return protect_customer_decision(ready_stock_decision)

    if _is_catalog_delivery_timing_decline(text, history):
        return AgentDecision(
            reply="Entendo 😊 Por nada! Se precisar, estou à disposição.",
            confidence="high",
        )

    from app.agent_handlers.catalog import _try_iphone_battery_options

    battery_options = await _try_iphone_battery_options(self, text, history)
    if battery_options is not None:
        return protect_customer_decision(battery_options)
    return None

"""Catalog policy stage of the ordered customer response pipeline."""

from __future__ import annotations

import re

from app.agent import (
    CATALOG_PRICE_NEGOTIATION_REASON,
    CATALOG_PRICE_NEGOTIATION_REPLY,
    PAYMENT_METHODS_REPLY,
    _is_catalog_price_negotiation,
    _is_contextual_boleto_followup,
    _is_lunch_hours_request,
    _is_product_availability_request,
    _is_reservation_request,
    _is_tomorrow_store_status_request,
    _is_visit_request,
    _store_hours_reply,
)
from app.safety import protect_customer_decision
from app.schemas import AgentDecision
from app.trade_in import (
    NON_APPLE_TRADE_IN_REPLY,
    PARTS_BUYBACK_REPLY,
    PURCHASE_WITHOUT_TRADE_IN_REPLY,
    TRADE_IN_FORM,
    is_contextual_generic_device_purchase_request,
    is_non_apple_trade_in_request,
    is_parts_buyback_request,
    is_purchase_without_trade_in_request,
    is_trade_in_context_request,
    is_trade_in_request,
    trade_in_em_andamento,
)


async def route_catalog_policy(
    self, text, history, image_description, combined_request, quote_history
) -> AgentDecision | None:
    if is_parts_buyback_request(combined_request):
        # A photo description can mention components of the device offered
        # in the customer's caption. Give the caption priority in that case.
        if (
            image_description
            and is_trade_in_request(text)
            and not is_purchase_without_trade_in_request(text, history)
        ) or (
            not is_purchase_without_trade_in_request(combined_request)
            and is_trade_in_context_request(combined_request, history)
        ):
            return AgentDecision(
                reply=TRADE_IN_FORM,
                handoff=False,
                confidence="high",
            )
        return AgentDecision(reply=PARTS_BUYBACK_REPLY, confidence="high")
    if is_non_apple_trade_in_request(combined_request):
        return AgentDecision(reply=NON_APPLE_TRADE_IN_REPLY, confidence="high")
    # A purchase deadline can follow a store visit invitation in history.
    # Keep it in the buying flow unless the customer asks to schedule.
    if (
        is_contextual_generic_device_purchase_request(text, history)
        and not _is_visit_request(text)
        and not _is_reservation_request(text)
    ):
        return AgentDecision(
            reply=PURCHASE_WITHOUT_TRADE_IN_REPLY,
            confidence="high",
        )
    current_day_decision = self._try_current_day_information(text)
    if _is_lunch_hours_request(text):
        lunch_reply = "Durante os dias de atendimento, ficamos abertos no horário do almoço."
        decision = self._try_visit_scheduling(text, history) or current_day_decision
        if decision is None:
            decision = AgentDecision(reply=_store_hours_reply(self.faq), confidence="high")
        return protect_customer_decision(
            decision.model_copy(update={"reply": f"{lunch_reply} {decision.reply}"})
        )
    if current_day_decision is not None:
        if _is_visit_request(text) or _is_reservation_request(text):
            visit_decision = self._try_visit_scheduling(text, history)
            if visit_decision is not None:
                return protect_customer_decision(visit_decision)
        if _is_tomorrow_store_status_request(text):
            clauses = re.split(r"[!?;]|\.(?=\s)|\n|\s+e\s+(?=quanto\s+custa)", text, flags=re.IGNORECASE)
            for clause in clauses:
                if not _is_product_availability_request(clause):
                    continue
                catalog_decision = await self._try_product_availability(clause)
                if catalog_decision is not None:
                    return protect_customer_decision(
                        catalog_decision.model_copy(
                            update={"reply": f"{current_day_decision.reply}\n\n{catalog_decision.reply}"}
                        )
                    )
        return protect_customer_decision(current_day_decision)
    catalog_price_recall_decision = await self._try_catalog_price_recall(combined_request)
    if catalog_price_recall_decision is not None:
        return protect_customer_decision(catalog_price_recall_decision)
    if _is_catalog_price_negotiation(combined_request, history):
        return protect_customer_decision(
            AgentDecision(
                reply=CATALOG_PRICE_NEGOTIATION_REPLY,
                handoff=True,
                handoff_reason=CATALOG_PRICE_NEGOTIATION_REASON,
                confidence="high",
            )
        )
    from app.agent_handlers.catalog import _catalog_condition_selection_query

    if not image_description and _catalog_condition_selection_query(text, history):
        condition_quote = await self._try_product_availability(text, history=history)
        if condition_quote is not None:
            return protect_customer_decision(condition_quote)

    seminovo_confirmation_decision = await self._try_known_seminovo_price_confirmation(text, history)
    if seminovo_confirmation_decision is not None:
        return protect_customer_decision(seminovo_confirmation_decision)
    if (
        _is_contextual_boleto_followup(text, history)
        and not trade_in_em_andamento(history)
        and not is_trade_in_context_request(combined_request, history)
    ):
        return protect_customer_decision(
            AgentDecision(
                reply=self.faq.get("pagamento") or PAYMENT_METHODS_REPLY,
                confidence="high",
            )
        )
    sealed_order_payment_decision = self._try_sealed_order_payment(text, history)
    if sealed_order_payment_decision is not None:
        return protect_customer_decision(sealed_order_payment_decision)
    if not image_description:
        from app.agent_handlers.store import _try_catalog_multiple_questions

        multi_question_answer = await _try_catalog_multiple_questions(self, text, quote_history)
        if multi_question_answer is not None:
            return protect_customer_decision(multi_question_answer)
    return None

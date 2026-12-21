"""Evaluation stage of the ordered customer response pipeline."""

from __future__ import annotations

from app.safety import protect_customer_decision
from app.schemas import AgentDecision
from app.service_plans import collect_profile, profile_followup
from app.llm_usage import economy_mode
from app.trade_in import (
    DOWNGRADE_EVALUATION_REPLY,
    DOWNGRADE_MODEL_QUESTION,
    NON_APPLE_TRADE_IN_REPLY,
    TRADE_IN_BRAND_POLICY_REPLY,
    TRADE_IN_FORM,
    TRADE_IN_NEGOTIATION_REPLY,
    TRADE_IN_REASON,
    is_completed_trade_in_form,
    is_downgrade_request,
    is_non_apple_trade_in_request,
    is_offered_iphone_value_followup,
    is_parts_buyback_request,
    is_pending_trade_in_evaluation_followup,
    is_pending_trade_in_form_send_request,
    is_trade_in_brand_policy_question,
    is_trade_in_negotiation,
    is_trade_in_partial_device_profile,
    is_trade_in_requested_value_response,
    is_unlabeled_trade_in_form_response,
    trade_in_em_andamento,
)


async def route_evaluation(self, text, history, image_description, trade_target) -> AgentDecision | None:
    if is_trade_in_brand_policy_question(text):
        return AgentDecision(reply=TRADE_IN_BRAND_POLICY_REPLY, confidence="high")
    form_completed = is_completed_trade_in_form(text)
    unlabeled_form_response = is_unlabeled_trade_in_form_response(text, history)
    if form_completed:
        if trade_target:
            return protect_customer_decision(
                await self._try_trade_in_with_catalog_target(
                    trade_target,
                    form_completed=True,
                )
            )
        return AgentDecision(
            reply=TRADE_IN_NEGOTIATION_REPLY,
            handoff=True,
            handoff_reason=TRADE_IN_REASON,
            confidence="high",
        )
    profile_active = (
        self.turn_interpreter is not None and self.settings.trade_profile_enabled
        and self.settings.service_planning_enabled and not image_description and not trade_target
        and not economy_mode() and profile_followup(text, history)
    )
    if unlabeled_form_response or (not profile_active and is_trade_in_requested_value_response(text, history)):
        return AgentDecision(
            reply=TRADE_IN_NEGOTIATION_REPLY,
            handoff=True,
            handoff_reason=TRADE_IN_REASON,
            confidence="high",
        )
    if trade_in_em_andamento(history) and is_trade_in_negotiation(text):
        return AgentDecision(
            reply=TRADE_IN_NEGOTIATION_REPLY,
            handoff=True,
            handoff_reason=TRADE_IN_REASON,
            confidence="high",
        )
    if is_non_apple_trade_in_request(text) and not is_parts_buyback_request(text):
        return AgentDecision(reply=NON_APPLE_TRADE_IN_REPLY, confidence="high")
    if is_downgrade_request(text):
        return AgentDecision(
            reply=(
                DOWNGRADE_MODEL_QUESTION
                if trade_in_em_andamento(history)
                else DOWNGRADE_EVALUATION_REPLY
            ),
            confidence="high",
        )
    if is_pending_trade_in_form_send_request(text, history):
        return AgentDecision(
            reply=TRADE_IN_FORM,
            handoff=False,
            confidence="high",
        )
    if is_offered_iphone_value_followup(text, history):
        return AgentDecision(
            reply=(
                "Podemos avaliar esse iPhone. O valor depende do estado do aparelho. "
                "Você pode preencher a ficha que te enviei com os dados dele? "
                "Se puder, mande fotos também."
            ),
            confidence="high",
        )
    if is_pending_trade_in_evaluation_followup(text, image_description, history):
        return AgentDecision(
            reply=TRADE_IN_FORM,
            handoff=False,
            confidence="high",
        )
    if profile_active:
        profile = await collect_profile(self, text, history)
        if profile is not None:
            return profile
    if is_trade_in_partial_device_profile(text, history):
        decision = await self._run_customer_agent(text, history, image_description)
        if decision is not None and not decision.product_references:
            return decision
        return AgentDecision(
            reply=(
                "Recebi os dados do seu iPhone. Pode me enviar os itens que "
                "ainda faltam na lista de avaliação?"
            ),
            confidence="high",
        )
    return None

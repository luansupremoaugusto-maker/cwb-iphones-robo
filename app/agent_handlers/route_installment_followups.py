"""Installment followups stage of the ordered customer response pipeline."""

from __future__ import annotations

from app.agent import (
    _is_accessory_inclusion_question,
    _is_full_installment_request,
    _is_specific_installment_request,
    _is_warranty_request,
)
from app.safety import protect_customer_decision
from app.schemas import AgentDecision


async def route_installment_followups(
    self, text, history, image_description, quote_history
) -> AgentDecision | None:
    installment_rate_decision = await self._try_installment_rate_question(
        text,
        history=history,
        image_description=image_description,
    )
    if installment_rate_decision is not None:
        return protect_customer_decision(installment_rate_decision)

    if _is_warranty_request(text) and _is_accessory_inclusion_question(text):
        combined_policy_decision = await self._try_warranty(text, history)
        if combined_policy_decision is not None:
            return protect_customer_decision(combined_policy_decision)

    accessory_inclusion_decision = await self._try_accessory_inclusion_information(text, quote_history)
    if accessory_inclusion_decision is not None:
        return protect_customer_decision(accessory_inclusion_decision)

    if not (_is_specific_installment_request(text) or _is_full_installment_request(text)):
        battery_detail_decision = await self._try_battery_detail(text, history)
        if battery_detail_decision is not None:
            return protect_customer_decision(battery_detail_decision)

    rate_followup_decision = await self._try_rate_model_followup(text, history)
    if rate_followup_decision is not None:
        return protect_customer_decision(rate_followup_decision)

    model_installment_decision = await self._try_model_installment_followup(text, history)
    if model_installment_decision is not None:
        return protect_customer_decision(model_installment_decision)

    installment_unit_selection = await self._try_installment_unit_selection(
        text,
        history,
    )
    if installment_unit_selection is not None:
        return protect_customer_decision(installment_unit_selection)

    case_accessory_decision = self._try_case_accessory_information(text)
    if case_accessory_decision is not None:
        return protect_customer_decision(case_accessory_decision)
    return None

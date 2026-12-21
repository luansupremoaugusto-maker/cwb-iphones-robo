"""Payment requests stage of the ordered customer response pipeline."""

from __future__ import annotations

from app.safety import protect_customer_decision
from app.schemas import AgentDecision


async def route_payment_requests(
    self, text, history, image_description, quote_history
) -> AgentDecision | None:
    from app.agent_handlers.photo_requests import resolve_photo_request

    photos = await resolve_photo_request(self, text, history, image_description)
    if photos is not None:
        return photos

    from app.agent_handlers.payments import _try_installment_requests

    installment_decision = await _try_installment_requests(
        self,
        text,
        history,
        quote_history=quote_history,
        image_description=image_description,
    )
    if installment_decision is not None:
        return protect_customer_decision(installment_decision)

    payment_link_decision = await self._try_payment_link(text, history)
    if payment_link_decision is not None:
        return protect_customer_decision(payment_link_decision)

    cash_price_decision = self._try_cash_price_followup(text, history)
    if cash_price_decision is not None:
        return protect_customer_decision(cash_price_decision)

    price_policy_decision = self._try_price_policy(text)
    if price_policy_decision is not None:
        return protect_customer_decision(price_policy_decision)

    combined_warranty_payment_decision = await self._try_combined_warranty_payment(
        text,
        history,
    )
    if combined_warranty_payment_decision is not None:
        return protect_customer_decision(combined_warranty_payment_decision)

    boleto_installment_decision = self._try_boleto_installment(text)
    if boleto_installment_decision is not None:
        return protect_customer_decision(boleto_installment_decision)

    delivery_payment_decision = self._try_delivery_payment(text, history)
    if delivery_payment_decision is not None:
        return protect_customer_decision(delivery_payment_decision)

    combined_catalog_payment_decision = await self._try_combined_catalog_payment_methods(
        text,
        history,
    )
    if combined_catalog_payment_decision is not None:
        return protect_customer_decision(combined_catalog_payment_decision)

    payment_methods_decision = self._try_payment_methods(text)
    if payment_methods_decision is not None:
        return protect_customer_decision(payment_methods_decision)
    return None

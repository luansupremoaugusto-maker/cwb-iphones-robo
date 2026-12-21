"""Remaining requests stage of the ordered customer response pipeline."""

from __future__ import annotations

from app.agent import (
    _iphone_variant_selection,
    _is_specific_installment_request,
    _pending_iphone_variant_catalog_context,
)
from app.safety import protect_customer_decision
from app.schemas import AgentDecision


async def route_remaining_requests(self, text, history, image_description) -> AgentDecision | None:
    catalog_product_decision = await self._try_catalog_product_reference(
        text,
        image_description=image_description,
    )
    if catalog_product_decision is not None:
        return protect_customer_decision(catalog_product_decision)

    previous = history[-1] if history else {}
    variant_quote = _iphone_variant_selection(
        text, previous.get("content", "") if previous.get("role") == "assistant" else ""
    ) or _pending_iphone_variant_catalog_context(text, history)
    if variant_quote is not None:
        quoted = await self._try_product_availability(
            variant_quote,
            report_unavailable_models=True,
            offer_other_models=False,
        )
        if quoted is not None:
            return protect_customer_decision(quoted)

    availability_decision = await self._try_available_products(text)
    if availability_decision is not None:
        return protect_customer_decision(availability_decision)

    product_availability_decision = await self._try_product_availability(
        text,
        history=history,
        image_description=image_description,
    )
    if product_availability_decision is not None:
        return protect_customer_decision(product_availability_decision)

    physical_store_decision = self._try_physical_store(text)
    if physical_store_decision is not None:
        return protect_customer_decision(physical_store_decision)

    photo_decision = await self._try_product_photos(
        text,
        history,
        image_description=image_description,
    )
    if photo_decision is not None:
        return protect_customer_decision(self._sanitize_image_urls(photo_decision))

    warranty_decision = await self._try_warranty(text, history)
    if warranty_decision is not None:
        return protect_customer_decision(warranty_decision)

    specific_installment_decision = (
        await self._try_specific_installment(text, history)
        if not _is_specific_installment_request(text)
        else None
    )
    if specific_installment_decision is not None:
        return protect_customer_decision(specific_installment_decision)

    full_installment_decision = await self._try_full_installment_table(
        text,
        history,
        image_description=image_description,
    )
    if full_installment_decision is not None:
        return protect_customer_decision(full_installment_decision)
    return None

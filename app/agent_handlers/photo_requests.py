"""Combine explicit photo requests with pricing and payment questions."""

from __future__ import annotations

import re

from app.agent import (
    PRODUCT_PHOTO_HANDOFF_REASON,
    _has_photo_request_in_history,
    _has_product_reference,
    _is_explicit_catalog_price_request,
    _is_explicit_photo_request,
    _is_installment_rate_question,
    _is_payment_methods_question,
    _is_photo_retry_request,
    _normalize,
    _photo_price_selectors,
    _product_context_query,
)
from app.safety import protect_customer_decision
from app.schemas import AgentDecision


async def resolve_photo_request(self, text, history, image_description) -> AgentDecision | None:
    # Resolve explicit photo requests before catalog availability can
    # replace the requested photos with a stock listing. Preserve a second
    # payment answer or installment simulation when WhatsApp batches that
    # question into the same turn.
    if _is_explicit_photo_request(text) and len(_photo_price_selectors(text)) < 2:
        photo_decision = await self._try_product_photos(
            text,
            history,
            image_description=image_description,
        )
        catalog_request_text = re.sub(
            r"\b(?:fotos?|imagens?)\b",
            " ",
            text,
            flags=re.IGNORECASE,
        )
        catalog_price_cue = bool(
            re.search(
                r"\b(?:pre[cç]os?|valor(?:es)?|custa|cotacao)\b"
                r"|\bquanto\s+(?:custa|fica)\b",
                _normalize(text),
            )
        )
        catalog_context_query = _product_context_query(
            catalog_request_text,
            history,
        )
        catalog_details_requested = bool(
            re.search(
                r"\b(?:(?:fotos?|imagens?)\s+e\s+(?:mais\s+)?(?:informacoes|detalhes)"
                r"|(?:informacoes|detalhes)\s+e\s+(?:fotos?|imagens?))\b",
                _normalize(text),
            )
            and _has_product_reference(_normalize(catalog_context_query))
        )
        catalog_requested = catalog_details_requested or (
            catalog_price_cue and _is_explicit_catalog_price_request(catalog_context_query)
        )
        catalog_decision = (
            await self._try_product_availability(
                f"{catalog_request_text}\nQual o preço e a disponibilidade?"
                if catalog_details_requested
                else catalog_request_text,
                history=history,
                image_description=image_description,
                offer_other_models=not catalog_details_requested,
            )
            if catalog_requested
            else None
        )
        if photo_decision is None and catalog_decision is not None:
            photo_decision = AgentDecision(
                reply=(
                    "Não consegui confirmar as fotos desses aparelhos agora. "
                    "Vou encaminhar sua solicitação para um atendente confirmar."
                ),
                handoff=True,
                handoff_reason=PRODUCT_PHOTO_HANDOFF_REASON,
                confidence="low",
            )
        elif photo_decision is None and catalog_requested:
            return protect_customer_decision(
                AgentDecision(
                    reply=(
                        "Não consegui confirmar a disponibilidade, os valores ou "
                        "as fotos desses aparelhos agora. Vou encaminhar sua "
                        "solicitação para um atendente confirmar."
                    ),
                    handoff=True,
                    handoff_reason=PRODUCT_PHOTO_HANDOFF_REASON,
                    confidence="low",
                )
            )
        if photo_decision is not None:
            if catalog_decision is not None:
                confidence_order = {"low": 0, "medium": 1, "high": 2}
                photo_decision = photo_decision.model_copy(
                    update={
                        "reply": (
                            f"{catalog_decision.reply.rstrip()}\n\n{photo_decision.reply.lstrip()}"
                        ),
                        "handoff": photo_decision.handoff or catalog_decision.handoff,
                        "handoff_reason": (
                            photo_decision.handoff_reason or catalog_decision.handoff_reason
                        ),
                        "confidence": min(
                            (photo_decision.confidence, catalog_decision.confidence),
                            key=confidence_order.__getitem__,
                        ),
                        "product_references": list(
                            dict.fromkeys(
                                [
                                    *catalog_decision.product_references,
                                    *photo_decision.product_references,
                                ]
                            )
                        ),
                    }
                )
            elif catalog_requested:
                photo_decision = photo_decision.model_copy(
                    update={
                        "reply": (
                            f"{photo_decision.reply.rstrip()}\n\n"
                            "Não consegui confirmar a disponibilidade ou os "
                            "valores desses aparelhos agora. Vou encaminhar sua "
                            "solicitação para um atendente confirmar."
                        ),
                        "handoff": True,
                        "handoff_reason": (
                            photo_decision.handoff_reason or PRODUCT_PHOTO_HANDOFF_REASON
                        ),
                        "confidence": "low",
                    }
                )
            installment_decision = await self._try_photo_installment_simulation(
                text,
                history,
                image_description=image_description,
            )
            if installment_decision is not None:
                confidence_order = {"low": 0, "medium": 1, "high": 2}
                confidence = min(
                    (photo_decision.confidence, installment_decision.confidence),
                    key=confidence_order.__getitem__,
                )
                photo_decision = photo_decision.model_copy(
                    update={
                        "reply": (
                            f"{photo_decision.reply.rstrip()}\n\n{installment_decision.reply.lstrip()}"
                        ),
                        "handoff": photo_decision.handoff or installment_decision.handoff,
                        "handoff_reason": (
                            photo_decision.handoff_reason or installment_decision.handoff_reason
                        ),
                        "confidence": confidence,
                        "product_references": list(
                            dict.fromkeys(
                                [
                                    *photo_decision.product_references,
                                    *installment_decision.product_references,
                                ]
                            )
                        ),
                    }
                )
            if _is_payment_methods_question(text) or _is_installment_rate_question(text):
                payment_decision = self._try_payment_methods(text)
                if payment_decision is None:
                    payment_decision = await self._try_installment_rate_question(
                        text,
                        history=history,
                    )
                if payment_decision is not None:
                    photo_decision = photo_decision.model_copy(
                        update={
                            "reply": (
                                f"{payment_decision.reply.rstrip()}\n\n{photo_decision.reply.lstrip()}"
                            )
                        }
                    )
            delivery = self._try_delivery_or_pickup(text, history)
            if delivery is not None:
                photo_decision = photo_decision.model_copy(
                    update={
                        "reply": f"{photo_decision.reply.rstrip()}\n\n{delivery.reply}",
                        "handoff": photo_decision.handoff or delivery.handoff,
                        "handoff_reason": photo_decision.handoff_reason or delivery.handoff_reason,
                    }
                )
            return protect_customer_decision(self._sanitize_image_urls(photo_decision))
        if not _is_photo_retry_request(text) or _has_photo_request_in_history(
            history,
            current_text=text,
        ):
            return protect_customer_decision(
                AgentDecision(
                    reply=(
                        "Não consegui confirmar as fotos desse aparelho agora. "
                        "Vou encaminhar sua solicitação para um atendente confirmar."
                    ),
                    handoff=True,
                    handoff_reason=PRODUCT_PHOTO_HANDOFF_REASON,
                    confidence="low",
                )
            )

    return None

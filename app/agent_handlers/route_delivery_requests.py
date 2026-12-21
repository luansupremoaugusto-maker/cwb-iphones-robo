"""Delivery requests stage of the ordered customer response pipeline."""

from __future__ import annotations

import re

from app.adapters.catalog_cache import (
    _requested_iphone_model_keys,
)
from app.agent import (
    _CATALOG_ALTERNATIVE_SEARCH_ACK_RE,
    _is_handoff_confirmation,
    _is_product_availability_request,
    _normalize,
)
from app.safety import protect_customer_decision
from app.schemas import AgentDecision


async def route_delivery_requests(self, text, history, image_description) -> AgentDecision | None:
    if _CATALOG_ALTERNATIVE_SEARCH_ACK_RE.fullmatch(_normalize(text)):
        from app.agent_handlers.catalog import _accepted_iphone_alternatives

        alternatives = await _accepted_iphone_alternatives(self, text, history)
        if alternatives is not None:
            return protect_customer_decision(alternatives)

    delivery_pickup_decision = self._try_delivery_or_pickup(text, history)
    if delivery_pickup_decision is not None:
        clauses = re.split(
            r"[?!;\n]+\s*(?:e\s+)?|\s+e\s+(?=(?:se\s+)?"
            r"(?:(?:voc[eê]s|vcs)\s+)?(?:faz\w*\s+entrega|entregam|"
            r"tem\s+entrega|posso\s+retirar)\b)",
            text,
            flags=re.IGNORECASE,
        )
        catalog_clauses = [
            clause.strip()
            for clause in clauses
            if _requested_iphone_model_keys(clause) and _is_product_availability_request(clause, history)
        ]
        if len(clauses) > 1 and catalog_clauses:
            catalog_decision = await self._try_product_availability(
                "\n".join(catalog_clauses),
                history=history,
                image_description=image_description,
                report_unavailable_models=True,
                offer_other_models=False,
            )
            if catalog_decision is not None:
                return protect_customer_decision(
                    catalog_decision.model_copy(
                        update={
                            "reply": f"{catalog_decision.reply}\n\n{delivery_pickup_decision.reply}",
                            "handoff": catalog_decision.handoff or delivery_pickup_decision.handoff,
                            "handoff_reason": (
                                catalog_decision.handoff_reason
                                or delivery_pickup_decision.handoff_reason
                            ),
                        }
                    )
                )
        return protect_customer_decision(delivery_pickup_decision)

    if _is_handoff_confirmation(text, history):
        return protect_customer_decision(
            AgentDecision(
                reply="Perfeito! Vou encaminhar seu pedido para um atendente finalizar o atendimento.",
                handoff=True,
                handoff_reason="Cliente confirmou o encaminhamento para atendimento humano",
                confidence="high",
            )
        )

    visit_decision = self._try_visit_scheduling(text, history)
    if visit_decision is not None:
        return protect_customer_decision(visit_decision)

    store_hours_decision = self._try_store_hours(text)
    if store_hours_decision is not None:
        return protect_customer_decision(store_hours_decision)
    return None

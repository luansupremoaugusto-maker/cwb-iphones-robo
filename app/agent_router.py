"""Ordered response routing after the public service safeguards."""

from __future__ import annotations

from app.agent import (
    _is_grouped_photo_installment_request,
    _is_same_entry_quote_correction,
    _is_trade_in_catalog_conflict,
    _should_use_early_photo_installment_interpreter,
    _should_use_turn_interpreter,
)
from app.agent_handlers.route_catalog_policy import route_catalog_policy
from app.agent_handlers.route_delivery_requests import route_delivery_requests
from app.agent_handlers.route_device_details import route_device_details
from app.agent_handlers.route_evaluation import route_evaluation
from app.agent_handlers.route_image_queries import route_image_queries
from app.agent_handlers.route_installment_followups import route_installment_followups
from app.agent_handlers.route_payment_requests import route_payment_requests
from app.agent_handlers.route_priority import route_priority
from app.agent_handlers.route_product_selection import route_product_selection
from app.agent_handlers.route_purchase import route_purchase
from app.agent_handlers.route_remaining_requests import route_remaining_requests
from app.offer_planner import plan_followup
from app.service_plans import service_plan
from app.safety import protect_customer_decision
from app.schemas import AgentDecision, TurnInterpretation
from app.trade_in import (
    trade_in_catalog_target,
)
from app.turn_interpreter import _catalog_choices


async def route_response(
    self,
    text: str,
    history: list[dict[str, str]] | None,
    image_description: str | None,
) -> AgentDecision:
    quoted_offer = None
    if history and history[-1].get("whatsapp_quote") == "true":
        quoted_offer = history[-1]
        history = history[:-1]
    decision = await route_priority(self, text, history, image_description, quoted_offer)
    if decision is not None:
        return decision

    turn_interpretation: TurnInterpretation | None = None
    ambiguous_agent_attempted = False
    early_interpreter_attempted = False
    combined_request = " ".join(part for part in (text, image_description) if part)
    trade_target = trade_in_catalog_target(text, history)
    decision = await route_evaluation(self, text, history, image_description, trade_target)
    if decision is not None:
        return decision

    quote_history = [*(history or []), quoted_offer] if quoted_offer else history
    if self.turn_interpreter is not None:
        trade_conflict = _is_trade_in_catalog_conflict(text)
        quote_correction = bool(quote_history and _is_same_entry_quote_correction(text))
        grouped_requests = _is_grouped_photo_installment_request(text)
        if not image_description and not quoted_offer and not trade_conflict:
            choices = _catalog_choices(text, history)
            if choices:
                return protect_customer_decision(
                    await self._resolve_catalog_choice(text, history, choices)
                )
            if not quote_correction and not trade_target:
                planned = await service_plan(self, text, history)
                if planned is None:
                    planned = await plan_followup(self, text, history)
                if planned is not None:
                    return protect_customer_decision(
                        self._sanitize_image_urls(planned, self._approved_catalog_photo_urls())
                    )
        if trade_conflict or quote_correction or grouped_requests:
            early_interpreter_attempted = True
            contextual = await self._resolve_contextual_turn(
                text,
                quote_history,
                image_description,
                trade_conflict=trade_conflict,
                quote_correction=quote_correction,
            )
            if contextual is not None:
                return protect_customer_decision(self._sanitize_image_urls(contextual))
    decision = await route_purchase(
        self, text, history, image_description, trade_target, combined_request
    )
    if decision is not None:
        return decision

    decision = await route_image_queries(self, text, history, image_description)
    if decision is not None:
        return decision

    decision = await route_catalog_policy(
        self, text, history, image_description, combined_request, quote_history
    )
    if decision is not None:
        return decision

    decision = await route_device_details(self, text, history, image_description, combined_request)
    if decision is not None:
        return decision

    # A simulation coupled to photos takes priority over photo-only handlers.
    # All other ambiguous requests give the deterministic routes first refusal.
    can_interpret = (
        not early_interpreter_attempted and self.turn_interpreter is not None and self.agent is not None
    )
    early = can_interpret and _should_use_early_photo_installment_interpreter(text, history)
    for before_handlers in (True, False):
        if not before_handlers:
            for stage, args in (
                (route_payment_requests, (quote_history,)),
                (route_delivery_requests, ()),
                (route_installment_followups, (quote_history,)),
                (route_product_selection, ()),
            ):
                decision = await stage(self, text, history, image_description, *args)
                if decision is not None:
                    return decision
        if not can_interpret or early != before_handlers:
            continue
        interpretation_text = "\n".join(
            part.strip() for part in (text, image_description) if part and part.strip()
        )
        if early or _should_use_turn_interpreter(interpretation_text, history):
            turn_interpretation, ambiguous_agent_attempted, decision = await self._try_semantic_response(
                text, history, image_description
            )
            if decision is not None:
                return decision

    decision = await route_remaining_requests(self, text, history, image_description)
    if decision is not None:
        return decision

    if self.offline:
        return protect_customer_decision(
            await self._offline_response(text, history=history, image_description=image_description)
        )
    if not self.settings.openai_api_key or self.agent is None:
        return AgentDecision(
            reply="Vou encaminhar sua mensagem para um atendente confirmar essa informação.",
            handoff=True,
            handoff_reason="OPENAI_API_KEY não configurada",
            confidence="low",
        )
    if not ambiguous_agent_attempted:
        decision = await self._run_customer_agent(
            text,
            history,
            image_description=image_description,
            interpretation=turn_interpretation,
        )
        if decision is not None:
            return decision
    return AgentDecision(
        reply="Vou encaminhar sua mensagem para um atendente confirmar essa informação.",
        handoff=True,
        handoff_reason="Falha no agente: chamada ou resposta inválida",
        confidence="low",
    )

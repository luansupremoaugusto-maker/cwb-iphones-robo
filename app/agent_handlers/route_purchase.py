"""Purchase stage of the ordered customer response pipeline."""

from __future__ import annotations

import re

from app.agent import (
    _combined_iphone_17_catalog_request,
    _is_photo_request,
    _is_same_day_pickup_request,
    _normalize,
)
from app.safety import protect_customer_decision
from app.schemas import AgentDecision
from app.trade_in import (
    TRADE_IN_FORM,
    is_non_apple_trade_in_request,
    is_parts_buyback_request,
    is_purchase_without_trade_in_request,
    is_trade_in_request,
    is_upgrade_buyback_price_request,
    trade_in_catalog_target,
    trade_in_em_andamento,
)


async def route_purchase(
    self, text, history, image_description, trade_target, combined_request
) -> AgentDecision | None:
    combined_catalog_request = (
        _combined_iphone_17_catalog_request(text, history)
        if not trade_in_em_andamento(history) and not _is_photo_request(text)
        else None
    )
    if combined_catalog_request is not None:
        return protect_customer_decision(
            await self._try_combined_iphone_17_catalog_and_trade_in(combined_catalog_request)
        )
    form_already_sent = trade_in_em_andamento(history)
    if trade_target and (not form_already_sent or not trade_in_catalog_target(text)):
        return protect_customer_decision(
            await self._try_trade_in_with_catalog_target(
                trade_target,
                form_completed=False,
                form_already_sent=form_already_sent,
            )
        )
    if (
        not image_description
        and not trade_in_em_andamento(history)
        and re.fullmatch(
            r"(?:(?:gostaria|queria|quero)\s+(?:de\s+)?"
            r"(?:informacoes|saber\s+mais)\s+"
            r"(?:sobre\s+)?(?:a\s+)?compra\s+de\s+(?:um\s+)?iphone"
            r"|(?:gostaria\s+de|queria|quero)\s+comprar\s+(?:um\s+)?iphone)"
            r"(?:\s*[,.;!?]\s*|\s+)(?:e\s+)?"
            r"(?:(?:tenho\s+interesse\s+em|quero|gostaria\s+de)\s+)?"
            r"trocar\s+(?:o\s+)?meu(?:\s+iphone)?[.!?]*",
            _normalize(text),
        )
    ):
        catalog_decision = await self._try_available_products(
            "Quais modelos de iPhone estão disponíveis?"
        )
        catalog_reply = (
            catalog_decision.reply
            if catalog_decision is not None
            else "Não consegui consultar a lista de iPhones agora."
        )
        return protect_customer_decision(
            AgentDecision(
                reply=f"{TRADE_IN_FORM}\n\n{catalog_reply}",
                confidence="high" if catalog_decision is not None else "medium",
            )
        )
    if (
        is_trade_in_request(text)
        and is_upgrade_buyback_price_request(text)
        and not is_non_apple_trade_in_request(combined_request)
        and not is_parts_buyback_request(combined_request)
        and not is_purchase_without_trade_in_request(text, history)
    ):
        return AgentDecision(
            reply=TRADE_IN_FORM,
            handoff=False,
            confidence="high",
        )
    store_condition_policy_decision = self._try_store_condition_policy_question(text)
    if store_condition_policy_decision is not None:
        return protect_customer_decision(store_condition_policy_decision)

    if _is_same_day_pickup_request(text):
        pickup_decision = self._try_delivery_or_pickup(text, history)
        if pickup_decision is not None:
            return protect_customer_decision(pickup_decision)

    normalized_stock_question = _normalize(text)
    if re.search(
        r"\bate\s+(?:o\s+)?(?:dia\s+\d{1,2}\b|\d{1,2}\s*(?:/|de\s+))",
        normalized_stock_question,
    ) and re.search(
        r"\b(?:tera|terao|vai\s+ter|vao\s+ter|vai\s+chegar|vao\s+chegar)\s+"
        r"mais\s+(?:modelos|opcoes|iphones|aparelhos)\b",
        normalized_stock_question,
    ):
        return AgentDecision(
            reply=(
                "Ainda não consigo confirmar se vão chegar mais opções desses modelos "
                "até essa data. A lista que te enviei mostra o estoque disponível "
                "no momento da consulta."
            ),
            confidence="high",
        )
    return None

"""Trade-in form safeguards and combined catalog requests."""

from __future__ import annotations

import re

from app.agent_rules.text import _normalize
from app.schemas import AgentDecision
from app.trade_in import (
    CONDITION_HANDOFF_REASON,
    CONDITION_HANDOFF_REPLY,
    NON_APPLE_TRADE_IN_REPLY,
    PURCHASE_WITHOUT_TRADE_IN_REPLY,
    TRADE_IN_FORM,
    TRADE_IN_NEGOTIATION_REPLY,
    TRADE_IN_REASON,
    has_explicit_trade_in_cue,
    is_non_apple_trade_in_request,
    is_parts_buyback_request,
    is_purchase_without_trade_in_request,
    is_trade_in_context_request,
    is_trade_in_request,
    trade_in_em_andamento,
)


def _is_device_condition_question(text: str | None) -> bool:
    normalized = _normalize(text)
    if not normalized:
        return False
    if re.search(
        r"\b(?:marcas?\s+de\s+uso|amassad\w*|riscos?\w*|"
        r"problema\w*.{0,30}funcionamento|funcionamento.{0,30}problema\w*|"
        r"arranh\w*|defeit\w*|quebrad\w*)\b",
        normalized,
    ):
        return True
    if re.search(
        r"\b(?:"
        r"(?:ja\s+)?foi\s+(?:trocad\w*|substituid\w*)\b.{0,20}"
        r"(?:tela|display|vidro|bateria|peca\w*)"
        r"|(?:tela|display|vidro|bateria|peca\w*)\b.{0,20}"
        r"(?:ja\s+)?foi\s+(?:trocad\w*|substituid\w*)"
        r"|bateria\b.{0,30}\b(?:trocad\w*|substituid\w*)"
        r"|(?:tela|display|vidro)\s+(?:e|esta|sao)?\s*original\w*"
        r"|(?:tudo|todas?\s+as\s+pecas?)\s+(?:e|esta|sao)?\s*original\w*"
        r")\b",
        normalized,
    ):
        return True
    return bool(
        re.search(r"\b(?:o\s+que|que)\s+(?:seria|e|significa)\b", normalized)
        and re.search(r"\b(?:branc\w*|pret\w*|manch\w*|pont\w*|marc\w*|suj\w*)\b", normalized)
        and re.search(
            r"\b(?:perto|proxim\w*|entrada\s+(?:do|da)\s+carregador|"
            r"conector|porta\s+(?:do|da|de)\s+carregador)\b",
            normalized,
        )
    )


def _has_explicit_trade_in_context(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    import app.agent as rules

    normalized = _normalize(text)
    current_trade_in_cue = has_explicit_trade_in_cue(text) or is_trade_in_request(text)
    has_exchange_phrase = bool(
        re.search(
            r"\b(?:na troca|para troca|parte do pagamento|como entrada|de entrada|retoma\w*)\b",
            normalized,
        )
    )
    if (
        _is_device_condition_question(text)
        and rules._is_payment_methods_question(text)
        and not has_exchange_phrase
    ):
        current_trade_in_cue = False
    else:
        current_trade_in_cue = current_trade_in_cue or is_trade_in_context_request(text, history)
    if current_trade_in_cue:
        return True
    return any(
        entry.get("role") == "user"
        and (
            has_explicit_trade_in_cue(entry.get("content")) or is_trade_in_request(entry.get("content"))
        )
        for entry in (history or [])[-8:]
    )


def _looks_like_trade_in_handoff(decision: AgentDecision) -> bool:
    normalized = _normalize(f"{decision.reply} {decision.handoff_reason}")
    has_device = re.search(
        r"\b(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular|aparelho|"
        r"usado|usada|seminovo|seminova)\b",
        normalized,
    )
    has_trade_in_language = re.search(
        r"\b(?:parte do pagamento|como entrada|para troca|trade[- ]?in)\b",
        normalized,
    ) or (
        re.search(r"\b(?:avaliacao|avaliar)\b", normalized)
        and re.search(
            r"\b(?:iphone|ipad|macbook|airpods?|apple\s+watch|"
            r"celular|aparelho|usado|usada|seminovo|seminova)\b",
            normalized,
        )
    )
    return bool(has_device and has_trade_in_language)


def _ensure_trade_in_form_before_handoff(
    decision: AgentDecision,
    text: str,
    history: list[dict[str, str]] | None,
    image_description: str | None = None,
) -> AgentDecision:
    """Send the evaluation form first, then transfer only after it is completed."""
    import app.agent as rules

    request_context = " ".join(
        part.strip() for part in (text, image_description) if part and part.strip()
    )

    if is_non_apple_trade_in_request(request_context):
        return decision.model_copy(
            update={
                "reply": NON_APPLE_TRADE_IN_REPLY,
                "handoff": False,
                "handoff_reason": None,
                "confidence": "high",
            }
        )

    if (
        not trade_in_em_andamento(history)
        and rules._is_catalog_buyer_interest(text)
        and rules._has_product_reference(_normalize(request_context))
        and _looks_like_trade_in_handoff(decision)
    ):
        return decision.model_copy(
            update={
                "reply": rules.CATALOG_BUYER_DETAILS_REPLY,
                "handoff": True,
                "handoff_reason": rules.CATALOG_BUYER_DETAILS_REASON,
                "confidence": "high",
            }
        )

    if rules._is_catalog_purchase_advice_question(request_context, history):
        return decision.model_copy(
            update={
                "reply": rules.CATALOG_BUYER_DETAILS_REPLY,
                "handoff": True,
                "handoff_reason": rules.CATALOG_BUYER_DETAILS_REASON,
                "confidence": "high",
            }
        )

    if not trade_in_em_andamento(history) and rules._is_catalog_price_negotiation(
        request_context, history
    ):
        return decision.model_copy(
            update={
                "reply": rules.CATALOG_PRICE_NEGOTIATION_REPLY,
                "handoff": True,
                "handoff_reason": rules.CATALOG_PRICE_NEGOTIATION_REASON,
                "confidence": "high",
            }
        )

    if (
        not trade_in_em_andamento(history)
        and is_purchase_without_trade_in_request(request_context, history)
        and _looks_like_trade_in_handoff(decision)
    ):
        return decision.model_copy(
            update={
                "reply": PURCHASE_WITHOUT_TRADE_IN_REPLY,
                "handoff": False,
                "handoff_reason": None,
                "confidence": "high",
                "product_references": [],
                "image_urls": [],
            }
        )
    normalized_reply = _normalize(decision.reply)
    mentions_evaluation_form = bool(
        re.search(r"\b(?:formulario|lista)\s+de\s+avaliacao\b", normalized_reply)
    )
    if trade_in_em_andamento(history):
        if mentions_evaluation_form and re.search(
            r"\bnao (?:tenho|temos|consigo acessar)\b[^.!?]*\b(?:formulario|lista)\b",
            normalized_reply,
        ):
            return AgentDecision(
                reply="Pode preencher a lista de avaliação que enviei aqui na conversa?",
                confidence="high",
            )
        return decision

    if not decision.handoff and not (
        mentions_evaluation_form
        and _looks_like_trade_in_handoff(decision)
        and not is_parts_buyback_request(request_context)
    ):
        return decision

    if _is_device_condition_question(request_context) and not _has_explicit_trade_in_context(
        request_context, history
    ):
        return decision.model_copy(
            update={
                "reply": CONDITION_HANDOFF_REPLY,
                "handoff": True,
                "handoff_reason": CONDITION_HANDOFF_REASON,
                "confidence": "high",
            }
        )

    request_context = " ".join(
        part.strip() for part in (text, image_description) if part and part.strip()
    )
    if not (
        is_trade_in_context_request(request_context, history) or _looks_like_trade_in_handoff(decision)
    ):
        return decision

    return decision.model_copy(
        update={
            "reply": TRADE_IN_FORM,
            "handoff": False,
            "handoff_reason": None,
            "confidence": "high",
        }
    )


# Keep app.agent imports stable while rules live in domain modules.


class TradeInHandlers:
    async def _try_combined_iphone_17_catalog_and_trade_in(
        self,
        catalog_request: str,
    ) -> AgentDecision:
        import app.agent as rules

        is_full_line_request = rules._is_broad_iphone_17_catalog_request(catalog_request)
        if is_full_line_request:
            query = "Quais modelos da linha completa do iPhone 17 estão disponíveis?"
            catalog_decision = await self._try_available_products(query)
            fallback = "No momento, não localizei opções da linha iPhone 17 disponíveis no catálogo."
        else:
            query = catalog_request.strip()
            if not re.search(r"\biphones?\s+17\b", _normalize(query)):
                model = re.search(r"\b17\b", query)
                if model:
                    query = f"{query[: model.start()]}iPhone {query[model.start() :]}"
            catalog_decision = await self._try_product_availability(query)
            fallback = "Não consegui confirmar agora a disponibilidade do modelo pedido."
        catalog_reply = catalog_decision.reply.strip() if catalog_decision is not None else fallback
        comparison_reply = (
            "Entre o iPhone 17 Pro e o Pro Max, a diferença mais prática é o tamanho: "
            "a tela do Pro tem 6,3 polegadas e a do Pro Max, 6,9 polegadas."
            if rules._has_iphone_17_pro_comparison_request(catalog_request)
            else ""
        )
        reply_parts = [catalog_reply]
        if comparison_reply:
            reply_parts.append(comparison_reply)
        reply_parts.append(TRADE_IN_FORM)
        return AgentDecision(
            reply="\n\n".join(reply_parts),
            confidence="high",
            product_references=(
                catalog_decision.product_references if catalog_decision is not None else []
            ),
            image_urls=(catalog_decision.image_urls if catalog_decision is not None else []),
        )

    async def _try_trade_in_with_catalog_target(
        self,
        catalog_request: str,
        *,
        form_completed: bool,
        form_already_sent: bool = False,
        only_if_available: bool = False,
    ) -> AgentDecision:
        catalog_decision = await self._try_product_availability(
            catalog_request, report_unavailable_models=True, offer_other_models=False
        )
        catalog_reply = (
            catalog_decision.reply.strip()
            if catalog_decision is not None
            else "Não consegui confirmar agora a disponibilidade das opções pedidas."
        )
        follow_up = TRADE_IN_NEGOTIATION_REPLY if form_completed else TRADE_IN_FORM
        include_follow_up = (form_completed or not form_already_sent) and (
            not only_if_available or bool(catalog_decision and catalog_decision.product_references)
        )
        return AgentDecision(
            reply=f"{catalog_reply}\n\n{follow_up}" if include_follow_up else catalog_reply,
            handoff=form_completed,
            handoff_reason=TRADE_IN_REASON if form_completed else None,
            confidence="high",
            product_references=(
                catalog_decision.product_references if catalog_decision is not None else []
            ),
            image_urls=(catalog_decision.image_urls if catalog_decision is not None else []),
        )

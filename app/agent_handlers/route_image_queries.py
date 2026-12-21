"""Image queries stage of the ordered customer response pipeline."""

from __future__ import annotations

from app.adapters.catalog_cache import (
    _requested_battery_health,
    _requested_iphone_model_keys,
)
from app.agent import (
    CATALOG_BUYER_DETAILS_REASON,
    CATALOG_BUYER_DETAILS_REPLY,
    _explicit_image_availability_query,
    _extract_entry_amount,
    _has_explicit_sealed_condition,
    _has_product_reference,
    _has_seminovo_reference,
    _is_catalog_buyer_interest,
    _is_explicit_catalog_price_request,
    _is_image_history_entry,
    _is_installment_rate_question,
    _is_no_interest_installment_question,
    _is_payment_methods_question,
    _is_specific_installment_request,
    _normalize,
    _recent_photographed_product,
    _visual_catalog_search_query,
    _visual_iphone_model_segments,
)
from app.installments import format_installment_rates
from app.safety import protect_customer_decision
from app.schemas import AgentDecision
from app.trade_in import (
    is_trade_in_context_request,
    trade_in_em_andamento,
)


async def route_image_queries(self, text, history, image_description) -> AgentDecision | None:
    if (
        image_description
        and _is_no_interest_installment_question(text)
        and _extract_entry_amount(text) is not None
        and not is_trade_in_context_request(text, history)
    ):
        product_query = _visual_catalog_search_query(
            image_description, list(getattr(self.cache, "items", []) or [])
        )
        rates = format_installment_rates(ask_for_model=False)
        if product_query:
            installment_query = product_query
            battery_health = _requested_battery_health(image_description)
            if battery_health is not None:
                installment_query += f" bateria {battery_health:g}%"
            installment = await self._try_entry_installment(f"{text}\n{installment_query}", history)
            if installment is not None:
                if not installment.reply.startswith(rates):
                    installment = installment.model_copy(
                        update={"reply": f"{rates}\n\n{installment.reply}"}
                    )
                return protect_customer_decision(installment)
            followup = (
                f"Não consegui confirmar o preço atual do {product_query} "
                "para simular o saldo com essa entrada."
            )
        else:
            followup = (
                "Você pode confirmar o modelo e a capacidade do iPhone da foto? "
                "Assim consigo consultar o preço e simular o saldo com a entrada."
            )
        return AgentDecision(
            reply=f"{rates}\n\n{followup}",
            confidence="high",
        )
    if image_description and not text.strip() and _has_seminovo_reference(_normalize(image_description)):
        # A catalog screenshot can confirm the model discussed in the photo
        # request. Look up that card in current stock, without resending photos.
        photographed_product = _recent_photographed_product(history)
        if photographed_product:
            models = _requested_iphone_model_keys(photographed_product)
            latest_requested_models = next(
                (
                    requested
                    for entry in reversed(history or [])
                    if entry.get("role") == "user"
                    and not _is_image_history_entry(entry.get("content", ""))
                    and (requested := _requested_iphone_model_keys(entry.get("content", "")))
                ),
                (),
            )
            segments = _visual_iphone_model_segments(image_description).get(models[0], ())
            if len(segments) == 1 and latest_requested_models == models:
                product_query = _visual_catalog_search_query(
                    segments[0], list(getattr(self.cache, "items", []) or [])
                )
                card = _normalize(segments[0])
                if _has_explicit_sealed_condition(card):
                    condition = " lacrado"
                elif _has_seminovo_reference(card) or not _has_explicit_sealed_condition(
                    _normalize(image_description)
                ):
                    condition = " seminovo"
                else:
                    condition = ""
                decision = await self._try_product_availability(
                    f"Tem {product_query or photographed_product}{condition} disponível?",
                    report_unavailable_models=True,
                    offer_other_models=False,
                )
                if decision is not None:
                    return protect_customer_decision(decision)
    stock_image_description = image_description
    if stock_image_description is None:
        previous_customer_message = next(
            (
                entry.get("content", "")
                for entry in reversed(history or [])
                if entry.get("role") == "user" and entry.get("content")
            ),
            "",
        )
        if _is_image_history_entry(previous_customer_message):
            stock_image_description = previous_customer_message
    stock_question = text
    interest_question = None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if image_description and len(lines) == 2:
        rate_lines = [line for line in lines if _is_installment_rate_question(line)]
        if len(rate_lines) == 1 and not _is_specific_installment_request(rate_lines[0]):
            interest_question = rate_lines[0]
            stock_question = lines[1] if lines[0] == interest_question else lines[0]
    image_availability_models = _explicit_image_availability_query(
        stock_question,
        stock_image_description,
        list(getattr(self.cache, "items", []) or []),
    )
    if image_availability_models is not None:
        if not image_availability_models:
            return protect_customer_decision(
                AgentDecision(
                    reply=(
                        "Não consegui identificar com segurança o modelo e a capacidade "
                        "na foto. Você pode me confirmar esses dados para eu consultar o estoque?"
                    ),
                    handoff=False,
                    confidence="medium",
                )
            )
        decision = await self._try_product_availability(
            f"{stock_question} {image_availability_models}",
            history=history,
        )
        if decision is not None:
            if interest_question:
                decision = decision.model_copy(
                    update={
                        "reply": (f"{format_installment_rates(ask_for_model=False)}\n\n{decision.reply}")
                    }
                )
            return protect_customer_decision(decision)
        return protect_customer_decision(
            AgentDecision(
                reply=(
                    "Não consegui consultar o estoque desse modelo agora. "
                    "Vou encaminhar a consulta para um atendente confirmar."
                ),
                handoff=True,
                handoff_reason="Falha ao consultar disponibilidade do produto identificado na imagem",
                confidence="low",
            )
        )
    if (
        image_description
        and _has_product_reference(_normalize(image_description))
        and _is_catalog_buyer_interest(text)
        and not trade_in_em_andamento(history)
    ):
        if _is_payment_methods_question(text) and not _is_explicit_catalog_price_request(text):
            payment_methods_decision = self._try_payment_methods(text)
            if payment_methods_decision is not None:
                return protect_customer_decision(payment_methods_decision)
        catalog_interest_decision = await self._try_product_availability(
            text,
            history=history,
            image_description=image_description,
            allow_buyer_interest_with_image=True,
        )
        if catalog_interest_decision is not None:
            return protect_customer_decision(catalog_interest_decision)
        return protect_customer_decision(
            AgentDecision(
                reply=CATALOG_BUYER_DETAILS_REPLY,
                handoff=True,
                handoff_reason=CATALOG_BUYER_DETAILS_REASON,
                confidence="high",
            )
        )
    return None

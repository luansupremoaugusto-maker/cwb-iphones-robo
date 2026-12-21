"""Ordered response routing after the public service safeguards."""

from __future__ import annotations

import re

from app.adapters.catalog_cache import (
    _requested_battery_health,
    _requested_iphone_model_keys,
)
from app.agent import (
    _CATALOG_ALTERNATIVE_SEARCH_ACK_RE,
    _DEVICE_REPAIR_HISTORY_QUESTION,
    CATALOG_BUDGET_OBJECTION_REPLY,
    CATALOG_BUYER_DETAILS_REASON,
    CATALOG_BUYER_DETAILS_REPLY,
    CATALOG_BUYER_INTEREST_CLARIFICATION_REPLY,
    CATALOG_PRICE_NEGOTIATION_REASON,
    CATALOG_PRICE_NEGOTIATION_REPLY,
    DEVICE_REPAIR_HISTORY_REASON,
    PAYMENT_METHODS_REPLY,
    TECHNICAL_ASSISTANCE_REASON,
    TECHNICAL_ASSISTANCE_REPLY,
    _combined_iphone_17_catalog_request,
    _explicit_image_availability_query,
    _extract_entry_amount,
    _has_catalog_condition_signal,
    _has_explicit_sealed_condition,
    _has_explicit_trade_in_context,
    _has_product_reference,
    _has_sealed_reference,
    _has_seminovo_reference,
    _iphone_models_without_screen_size,
    _iphone_variant_selection,
    _is_accessory_inclusion_question,
    _is_affirmative_first_iphone_statement,
    _is_available_list_request,
    _is_card_limit_objection,
    _is_catalog_budget_objection,
    _is_catalog_buyer_details_question,
    _is_catalog_buyer_interest,
    _is_catalog_delivery_timing_decline,
    _is_catalog_price_negotiation,
    _is_catalog_purchase_advice_question,
    _is_contextual_boleto_followup,
    _is_contextual_pronta_entrega_followup,
    _is_delivery_or_pickup_request,
    _is_device_condition_question,
    _is_explicit_catalog_price_request,
    _is_explicit_photo_request,
    _is_full_installment_request,
    _is_grouped_photo_installment_request,
    _is_handoff_confirmation,
    _is_image_history_entry,
    _is_installment_rate_question,
    _is_lunch_hours_request,
    _is_monthly_pix_request,
    _is_no_interest_installment_question,
    _is_original_box_question,
    _is_payment_methods_question,
    _is_photo_request,
    _is_photo_retry_request,
    _is_product_availability_request,
    _is_reservation_request,
    _is_same_day_pickup_request,
    _is_same_entry_quote_correction,
    _is_screen_size_question,
    _is_sealed_catalog_list_request,
    _is_seller_handoff_request,
    _is_short_confirmation_of_catalog_alternative_offer,
    _is_specific_installment_request,
    _is_store_hours_request,
    _is_technical_assistance_request,
    _is_tomorrow_store_status_request,
    _is_trade_in_catalog_conflict,
    _is_unresolved_iphone_model_selection,
    _is_visit_request,
    _is_warranty_request,
    _normalize,
    _pending_iphone_variant_catalog_context,
    _product_context_query,
    _recent_photographed_product,
    _requested_capacity_keys,
    _requested_catalog_colors,
    _should_use_early_photo_installment_interpreter,
    _should_use_turn_interpreter,
    _store_hours_reply,
    _visual_catalog_search_query,
    _visual_iphone_model_segments,
    standalone_greeting,
)
from app.installments import format_installment_rates
from app.safety import protect_customer_decision
from app.schemas import AgentDecision, TurnInterpretation
from app.trade_in import (
    CONDITION_HANDOFF_REASON,
    CONDITION_HANDOFF_REPLY,
    DOWNGRADE_EVALUATION_REPLY,
    DOWNGRADE_MODEL_QUESTION,
    NON_APPLE_TRADE_IN_REPLY,
    PARTS_BUYBACK_REPLY,
    PURCHASE_WITHOUT_TRADE_IN_REPLY,
    TRADE_IN_BRAND_POLICY_REPLY,
    TRADE_IN_FORM,
    TRADE_IN_NEGOTIATION_REPLY,
    TRADE_IN_REASON,
    has_explicit_trade_in_cue,
    is_completed_trade_in_form,
    is_contextual_generic_device_purchase_request,
    is_downgrade_request,
    is_non_apple_trade_in_request,
    is_offered_iphone_value_followup,
    is_parts_buyback_request,
    is_pending_trade_in_evaluation_followup,
    is_pending_trade_in_form_send_request,
    is_purchase_without_trade_in_request,
    is_trade_in_brand_policy_question,
    is_trade_in_context_request,
    is_trade_in_negotiation,
    is_trade_in_partial_device_profile,
    is_trade_in_request,
    is_trade_in_requested_value_response,
    is_unlabeled_trade_in_form_response,
    is_upgrade_buyback_price_request,
    trade_in_catalog_target,
    trade_in_em_andamento,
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
    if _is_original_box_question(text):
        return AgentDecision(
            reply=(
                "Vou pedir para um atendente confirmar se esse aparelho "
                "acompanha a caixa original e quais acessórios vêm com ele."
            ),
            handoff=True,
            handoff_reason="Confirmar caixa original e acessórios da unidade anunciada",
            confidence="high",
        )
    if not image_description:
        normalized_text = _normalize(text)
        if re.fullmatch(
            r"(?:gostaria de|quero|queria) (?:mais )?informacoes sobre um iphone[.!?]*",
            normalized_text,
        ):
            return AgentDecision(
                reply="Claro! Qual modelo de iPhone você tem em mente? Se viu um anúncio, pode mandar um print.",
                confidence="high",
            )
        if re.fullmatch(
            r"https?://(?:(?:www|m)\.)?facebook\.com/share/\S+",
            text.strip(),
            re.IGNORECASE,
        ):
            return AgentDecision(
                reply="Não consigo identificar o aparelho só pelo link do Facebook. Pode mandar um print do anúncio ou escrever o modelo e a cor?",
                confidence="high",
            )
        from app.agent_handlers.payments import _try_card_price_comparison

        card_price_comparison = _try_card_price_comparison(
            text, [*(history or []), quoted_offer] if quoted_offer else history
        )
        if card_price_comparison is not None:
            return protect_customer_decision(card_price_comparison)

        if _is_seller_handoff_request(text):
            return AgentDecision(
                reply="Claro! Vou encaminhar seu atendimento para um vendedor.",
                handoff=True,
                handoff_reason="Cliente pediu para conversar com um vendedor",
                confidence="high",
            )
        if _is_monthly_pix_request(text):
            return AgentDecision(
                reply=(
                    "O Pix é à vista. Parcelamos somente no cartão de crédito, "
                    "em até 18x na máquina física. Você pode dar uma entrada no Pix "
                    "e parcelar o restante no cartão."
                ),
                confidence="high",
            )
        if _is_card_limit_objection(text):
            return AgentDecision(
                reply=(
                    "Entendi 😊 Você pode dividir o pagamento entre cartões de crédito "
                    "ou dar uma entrada no Pix e parcelar o saldo no cartão, em até 18x. "
                    "Se quiser simular com entrada, me diga quanto consegue dar no Pix."
                ),
                confidence="high",
            )
        if re.search(
            r"\b(?:nao quero(?: receber)? mais|pare de (?:enviar|mandar)|"
            r"nao (?:precisa|mande|envie)(?: (?:de|enviar|mandar))? mais) (?:fotos?|imagens?)\b",
            normalized_text,
        ):
            return AgentDecision(reply="Tudo bem. Não vou enviar mais fotos.", confidence="high")

        photographed_product = _recent_photographed_product(history)
        if photographed_product and re.fullmatch(
            r"(?:misericordia[,! ]+)?nao para mais[.!?]*", normalized_text
        ):
            return AgentDecision(
                reply="Desculpa pelos envios repetidos. Vou parar por aqui.",
                confidence="high",
            )
        if _is_screen_size_question(text) and not _is_explicit_photo_request(text):
            product = photographed_product or _product_context_query(text, history)
            models = _iphone_models_without_screen_size(text) or _iphone_models_without_screen_size(
                product
            )
            if models == ((14, "pro"),):
                return AgentDecision(
                    reply="O iPhone 14 Pro tem tela de 6,1 polegadas na diagonal.",
                    confidence="high",
                )
        if photographed_product and re.fullmatch(
            r"(?:ainda )?(?:(?:esta|ta) )?disponivel[.!?]*", normalized_text
        ):
            models = _requested_iphone_model_keys(photographed_product)
            latest_model = next(
                (
                    models
                    for entry in reversed(history or [])
                    if entry.get("role") == "user"
                    and (models := _iphone_models_without_screen_size(entry.get("content", "")))
                ),
                (),
            )
            if not latest_model or latest_model == models:
                quote = await self._try_product_availability(
                    f"Tem {photographed_product} disponível em estoque?",
                    offer_other_models=False,
                )
                if quote is not None:
                    return protect_customer_decision(quote)
        if re.search(
            r"\b(?:e esse|e essa|e o mesmo|e a mesma)\b[^.!?]*"
            r"\b(?:pedi (?:a |as )?fotos?|ja me (?:mandou|enviou))\b",
            normalized_text,
        ) and not _is_photo_retry_request(text):
            items = list(getattr(self.cache, "items", []) or [])
            if photographed_product and all(
                selected and selected == sent
                for selected, sent in (
                    (
                        _requested_iphone_model_keys(text),
                        _requested_iphone_model_keys(photographed_product),
                    ),
                    (_requested_capacity_keys(text), _requested_capacity_keys(photographed_product)),
                    (
                        _requested_catalog_colors(text, items),
                        _requested_catalog_colors(photographed_product, items),
                    ),
                )
            ):
                return AgentDecision(
                    reply="Sim, é o mesmo aparelho das fotos que enviei.", confidence="high"
                )
            return AgentDecision(
                reply="Você pode me indicar a foto a que está se referindo? Assim confirmo a unidade.",
                confidence="medium",
            )
        salutation = standalone_greeting(text)
        if salutation:
            return AgentDecision(
                reply=f"{salutation.capitalize()}! 😊 Como posso te ajudar?",
                confidence="high",
            )
        if re.fullmatch(
            r"(?:ja )?comprei (?:um )?(?:iphone )?"
            r"(?:x[rs]?|se|\d{1,2}(?: pro max| pro| plus| mini)?) "
            r"(?:contigo|com voce|com voces|com vc) "
            r"(?:a|ha|faz) (?:uns|alguns|\d+) anos(?: atras)?(?: rs+)?[.!]*",
            normalized_text,
        ):
            return AgentDecision(
                reply="Que bom falar com você de novo! 😊 Como posso te ajudar hoje?",
                confidence="high",
            )
        catalog_query = None
        previous_reply = ""
        used_condition = re.fullmatch(
            r"(?:tudo (?:certo|bem)[,.!? ]+)?"
            r"(?:(?:gostaria de|queria|quero) saber )?"
            r"como sao os iphones(?: de voces)?[,.!? ]+"
            r"(?:usados|semi[ -]?novos)[.!?]*",
            normalized_text,
        )
        if used_condition or re.fullmatch(
            r"(?:(?:oi|ola|opa)[,.!? ]+)?(?:tudo bem[,.!? ]+)?"
            r"(?:(?:(?:gostaria|queria) de|quero) saber se )?"
            r"(?:(?:voce|voces|vc|vcs|a loja) )?"
            r"(?:tem|teria|vende|vendem|possui|possuem|trabalham? com) "
            r"(?:alguns? |um )?(?:celular(?:es)?|aparelhos?|iphones?) "
            r"(?:usados?|semi[ -]?novos?)(?: disponive(?:l|is))?[.!?]*",
            normalized_text,
        ):
            catalog_query = "Quais iPhones seminovos estão disponíveis?"
        elif re.fullmatch(
            r"(?:preciso de|quero|estou procurando) (?:um|outro) iphone"
            r"(?: (?:semi\s*novo|lacrado))?[.!?]*",
            normalized_text,
        ):
            condition = (
                " seminovo"
                if _has_seminovo_reference(normalized_text)
                else " lacrado"
                if _has_sealed_reference(normalized_text)
                else ""
            )
            catalog_query = f"Quais modelos de iPhone{condition} estão disponíveis?"
        elif more_iphones := re.fullmatch(
            r"(?:(?P<used>(?:tem|teria) mais (?:algum|outro) (?:iphone )?semi\s*novo)"
            r"|(?:(?:queria|gostaria de|quero) saber )?"
            r"quais mais (?:voce |voces |vc |vcs )?tem)[.!?]*",
            normalized_text,
        ):
            previous_reply = next(
                (
                    entry.get("content", "")
                    for entry in reversed(history or [])
                    if entry.get("role") == "assistant"
                ),
                "",
            )
            previous_context = _normalize(previous_reply)
            if (
                re.search(r"\biphone\b", previous_context)
                and _has_seminovo_reference(previous_context)
                and (more_iphones["used"] or not _has_sealed_reference(previous_context))
            ):
                catalog_query = "Quais iPhones seminovos estão disponíveis?"
        if catalog_query and not trade_in_em_andamento(history):
            decision = await self._try_available_products(catalog_query)
            if decision and previous_reply:
                stock_section = decision.reply.partition("\n\n")[2]
                if stock_section and stock_section in previous_reply.split("\n\n"):
                    return AgentDecision(
                        reply="No momento, esses são todos os iPhones seminovos disponíveis.",
                        confidence="high",
                    )
            if decision and used_condition:
                warranty = self.faq.get("garantia_seminovos")
                if warranty:
                    decision = decision.model_copy(update={"reply": f"{warranty}\n\n{decision.reply}"})
            return protect_customer_decision(
                decision
                or AgentDecision(
                    reply="Não consegui confirmar a lista de iPhones agora.",
                    confidence="medium",
                )
            )
        # Resolve shorthand before the generic catalog and semantic routes.
        stock_model = re.fullmatch(
            r"qual (?:o )?(?:iphone )?"
            r"(?P<model>1[1-9](?: e| pro max| pro| plus| mini| air)?) "
            r"(?:(?:voce|voces|vc|vcs) )?tem disponivel[.!?]*",
            normalized_text,
        )
        if stock_model:
            query = f"Tem iPhone {stock_model['model']} disponível?"
            decision = await self._try_product_availability(query)
            return protect_customer_decision(
                decision
                or AgentDecision(
                    reply="Não consegui confirmar a disponibilidade desse modelo agora.",
                    confidence="medium",
                )
            )
        if re.fullmatch(
            r"[^?]*?\bposso (?:enviar|mandar|passar) "
            r"(?:(?:as|algumas) )?(?:especificacoes|caracteristicas) "
            r"do iphone"
            r"(?: que (?:eu )?(?:estou procurando|procuro|quero))?"
            r"[.!?]*(?: pode ser[.!?]*)?",
            normalized_text,
        ):
            return AgentDecision(
                reply=(
                    "Claro, pode mandar as especificações do iPhone que você procura! "
                    "Se já souber o modelo, a capacidade ou se prefere lacrado ou "
                    "seminovo, pode me dizer também. 😊"
                ),
                confidence="high",
            )

    if not image_description:
        from app.agent_handlers.payments import _try_percentage_entry

        percentage_reply = await _try_percentage_entry(self, text, history, quoted_offer)
        if percentage_reply is not None:
            return protect_customer_decision(percentage_reply)

    turn_interpretation: TurnInterpretation | None = None
    ambiguous_agent_attempted = False
    early_interpreter_attempted = False
    combined_request = " ".join(part for part in (text, image_description) if part)
    if is_trade_in_brand_policy_question(text):
        return AgentDecision(reply=TRADE_IN_BRAND_POLICY_REPLY, confidence="high")
    form_completed = is_completed_trade_in_form(text)
    unlabeled_form_response = is_unlabeled_trade_in_form_response(text, history)
    trade_target = trade_in_catalog_target(text, history)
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
    if unlabeled_form_response or is_trade_in_requested_value_response(text, history):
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

    if is_parts_buyback_request(combined_request):
        # A photo description can mention components of the device offered
        # in the customer's caption. Give the caption priority in that case.
        if (
            image_description
            and is_trade_in_request(text)
            and not is_purchase_without_trade_in_request(text, history)
        ) or (
            not is_purchase_without_trade_in_request(combined_request)
            and is_trade_in_context_request(combined_request, history)
        ):
            return AgentDecision(
                reply=TRADE_IN_FORM,
                handoff=False,
                confidence="high",
            )
        return AgentDecision(reply=PARTS_BUYBACK_REPLY, confidence="high")
    if is_non_apple_trade_in_request(combined_request):
        return AgentDecision(reply=NON_APPLE_TRADE_IN_REPLY, confidence="high")
    # A purchase deadline can follow a store visit invitation in history.
    # Keep it in the buying flow unless the customer asks to schedule.
    if (
        is_contextual_generic_device_purchase_request(text, history)
        and not _is_visit_request(text)
        and not _is_reservation_request(text)
    ):
        return AgentDecision(
            reply=PURCHASE_WITHOUT_TRADE_IN_REPLY,
            confidence="high",
        )
    current_day_decision = self._try_current_day_information(text)
    if _is_lunch_hours_request(text):
        lunch_reply = "Durante os dias de atendimento, ficamos abertos no horário do almoço."
        decision = self._try_visit_scheduling(text, history) or current_day_decision
        if decision is None:
            decision = AgentDecision(reply=_store_hours_reply(self.faq), confidence="high")
        return protect_customer_decision(
            decision.model_copy(update={"reply": f"{lunch_reply} {decision.reply}"})
        )
    if current_day_decision is not None:
        if _is_visit_request(text) or _is_reservation_request(text):
            visit_decision = self._try_visit_scheduling(text, history)
            if visit_decision is not None:
                return protect_customer_decision(visit_decision)
        if _is_tomorrow_store_status_request(text):
            clauses = re.split(r"[!?;]|\.(?=\s)|\n|\s+e\s+(?=quanto\s+custa)", text, flags=re.IGNORECASE)
            for clause in clauses:
                if not _is_product_availability_request(clause):
                    continue
                catalog_decision = await self._try_product_availability(clause)
                if catalog_decision is not None:
                    return protect_customer_decision(
                        catalog_decision.model_copy(
                            update={"reply": f"{current_day_decision.reply}\n\n{catalog_decision.reply}"}
                        )
                    )
        return protect_customer_decision(current_day_decision)
    catalog_price_recall_decision = await self._try_catalog_price_recall(combined_request)
    if catalog_price_recall_decision is not None:
        return protect_customer_decision(catalog_price_recall_decision)
    if _is_catalog_price_negotiation(combined_request, history):
        return protect_customer_decision(
            AgentDecision(
                reply=CATALOG_PRICE_NEGOTIATION_REPLY,
                handoff=True,
                handoff_reason=CATALOG_PRICE_NEGOTIATION_REASON,
                confidence="high",
            )
        )
    from app.agent_handlers.catalog import _catalog_condition_selection_query

    if not image_description and _catalog_condition_selection_query(text, history):
        condition_quote = await self._try_product_availability(text, history=history)
        if condition_quote is not None:
            return protect_customer_decision(condition_quote)

    seminovo_confirmation_decision = await self._try_known_seminovo_price_confirmation(text, history)
    if seminovo_confirmation_decision is not None:
        return protect_customer_decision(seminovo_confirmation_decision)
    if (
        _is_contextual_boleto_followup(text, history)
        and not trade_in_em_andamento(history)
        and not is_trade_in_context_request(combined_request, history)
    ):
        return protect_customer_decision(
            AgentDecision(
                reply=self.faq.get("pagamento") or PAYMENT_METHODS_REPLY,
                confidence="high",
            )
        )
    sealed_order_payment_decision = self._try_sealed_order_payment(text, history)
    if sealed_order_payment_decision is not None:
        return protect_customer_decision(sealed_order_payment_decision)
    if not image_description:
        from app.agent_handlers.store import _try_catalog_multiple_questions

        policy_history = [*(history or []), quoted_offer] if quoted_offer else history
        multi_question_answer = await _try_catalog_multiple_questions(self, text, policy_history)
        if multi_question_answer is not None:
            return protect_customer_decision(multi_question_answer)

    if _is_catalog_purchase_advice_question(combined_request, history):
        return protect_customer_decision(
            AgentDecision(
                reply=CATALOG_BUYER_DETAILS_REPLY,
                handoff=True,
                handoff_reason=CATALOG_BUYER_DETAILS_REASON,
                confidence="high",
            )
        )
    if (
        _is_catalog_buyer_details_question(combined_request, history)
        and not _is_store_hours_request(combined_request)
        and not _is_full_installment_request(text)
        and not _is_specific_installment_request(text)
        and not (_is_warranty_request(text) and _is_payment_methods_question(text))
        and not (
            _is_delivery_or_pickup_request(combined_request, history)
            and not _has_catalog_condition_signal(combined_request)
        )
        and not trade_in_em_andamento(history)
        and not is_trade_in_context_request(combined_request, history)
    ):
        return protect_customer_decision(
            AgentDecision(
                reply=CATALOG_BUYER_DETAILS_REPLY,
                handoff=True,
                handoff_reason=CATALOG_BUYER_DETAILS_REASON,
                confidence="high",
            )
        )
    if (
        _DEVICE_REPAIR_HISTORY_QUESTION.search(_normalize(text))
        and not trade_in_em_andamento(history)
        and not _has_explicit_trade_in_context(combined_request, history)
    ):
        battery_question = re.search(r"\bbateria\s+(?:e\s+)?original\b", _normalize(text))
        details = (
            "se esse aparelho já passou por conserto e se a bateria é original"
            if battery_question
            else "se esse aparelho já passou por conserto"
        )
        return protect_customer_decision(
            AgentDecision(
                reply=f"Vou pedir a um atendente para confirmar {details}.",
                handoff=True,
                handoff_reason=DEVICE_REPAIR_HISTORY_REASON,
                confidence="high",
            )
        )

    if (
        _is_device_condition_question(combined_request)
        and not trade_in_em_andamento(history)
        and not _has_explicit_trade_in_context(combined_request, history)
    ):
        return protect_customer_decision(
            AgentDecision(
                reply=CONDITION_HANDOFF_REPLY,
                handoff=True,
                handoff_reason=CONDITION_HANDOFF_REASON,
                confidence="high",
            )
        )
    # OCR may append catalog copy that masks a clear offer in the customer's text.
    # A combined fallback is limited to explicit buyback cues in customer text,
    # so catalog descriptions cannot create trade-in intent on their own.
    text_trade_in_context = is_trade_in_context_request(text, history)
    combined_trade_in_context = is_trade_in_context_request(combined_request, history)
    if (text_trade_in_context and not is_purchase_without_trade_in_request(text)) or (
        combined_trade_in_context
        and has_explicit_trade_in_cue(text)
        and not is_non_apple_trade_in_request(text)
        and not is_purchase_without_trade_in_request(text)
    ):
        return AgentDecision(
            reply=TRADE_IN_FORM,
            handoff=False,
            confidence="high",
        )

    if _is_technical_assistance_request(combined_request):
        return protect_customer_decision(
            AgentDecision(
                reply=TECHNICAL_ASSISTANCE_REPLY,
                handoff=True,
                handoff_reason=TECHNICAL_ASSISTANCE_REASON,
                confidence="high",
            )
        )

    if _is_unresolved_iphone_model_selection(combined_request):
        is_first_iphone = _is_affirmative_first_iphone_statement(combined_request)
        return AgentDecision(
            reply=(
                "Que legal! 😊 Como é seu primeiro iPhone, posso te ajudar a escolher. "
                "Você já tem algum modelo em mente ou quer me contar seu uso e faixa de valor?"
                if is_first_iphone
                else "Claro 😊 Qual modelo de iPhone você tem em mente? "
                "Aí consulto as opções lacradas disponíveis para você."
            ),
            confidence="high",
        )

    if (
        _is_contextual_pronta_entrega_followup(text, history)
        and not _has_product_reference(_normalize(text))
        and not re.search(
            r"\b(?:foto|imagens?|parcel\w*|entrada|sinal|cartao|pagamento|pix|"
            r"garantia|bateria|saude|cor|endereco|horario|nota\s+fiscal)\b",
            _normalize(text),
        )
    ):
        ready_stock_decision = await self._try_product_availability(
            text,
            history=history,
            image_description=image_description,
        )
        if ready_stock_decision is not None:
            return protect_customer_decision(ready_stock_decision)

    if _is_catalog_delivery_timing_decline(text, history):
        return AgentDecision(
            reply="Entendo 😊 Por nada! Se precisar, estou à disposição.",
            confidence="high",
        )

    from app.agent_handlers.catalog import _try_iphone_battery_options

    battery_options = await _try_iphone_battery_options(self, text, history)
    if battery_options is not None:
        return protect_customer_decision(battery_options)

    interpretation_text = "\n".join(
        part.strip() for part in (text, image_description) if part and part.strip()
    )
    if (
        not early_interpreter_attempted
        and self.turn_interpreter is not None
        and self.agent is not None
        and _should_use_early_photo_installment_interpreter(text, history)
    ):
        early_interpreter_attempted = True
        (
            turn_interpretation,
            ambiguous_agent_attempted,
            semantic_decision,
        ) = await self._try_semantic_response(text, history, image_description)
        if semantic_decision is not None:
            return semantic_decision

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

    accessory_inclusion_decision = await self._try_accessory_inclusion_information(
        text, [*(history or []), quoted_offer] if quoted_offer else history
    )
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

    if _is_catalog_budget_objection(text, history):
        return AgentDecision(
            reply=CATALOG_BUDGET_OBJECTION_REPLY,
            confidence="high",
        )

    if _is_short_confirmation_of_catalog_alternative_offer(text, history):
        return AgentDecision(
            reply=(
                "Perfeito 😊 Me diga o valor máximo que quer considerar. "
                "Se preferir outro modelo, diga qual."
            ),
            confidence="high",
        )

    if (
        _is_catalog_buyer_interest(text)
        and not _requested_iphone_model_keys(text)
        and not _is_available_list_request(text)
        and not _is_sealed_catalog_list_request(text)
    ):
        recent_exchange = "\n".join(entry.get("content", "") for entry in (history or [])[-2:])
        context_models = _requested_iphone_model_keys(recent_exchange)
        has_identified_context = len(context_models) == 1
        if not has_identified_context:
            return AgentDecision(
                reply=CATALOG_BUYER_INTEREST_CLARIFICATION_REPLY,
                confidence="high",
            )

    # WhatsApp can batch a greeting, a bare model and a storage fragment.
    # Resolve this quote from the catalog so each price keeps its fulfillment type.
    if not image_description:
        model_capacity = re.fullmatch(
            r"(?:(?:bom dia|boa tarde|boa noite)(?: irmao| amigo)?[!.,]* )?"
            r"(?:o )?(?:iphone )?(?P<model>\d{1,2}(?: ?e| pro max| pro| plus| mini| air)?)"
            r"[.!?]* (?:de )?(?P<capacity>(?:64|128|256|512|500)(?: ?gb)?|[12] ?tb)"
            r"[.!?]*",
            _normalize(text),
        )
        if model_capacity:
            model, capacity = model_capacity.group("model", "capacity")
            if capacity.isdecimal():
                capacity += " GB"
            stock_quote = await self._try_product_availability(f"Tem iPhone {model} de {capacity}?")
            if stock_quote is not None:
                return protect_customer_decision(stock_quote)

    if not image_description:
        # An explicit stock question joined by "ou" needs a lookup for both models.
        stock_options = re.fullmatch(
            r"(?:(?:voce|voces|vc|vcs) )?(?:tem|teria|possuem) "
            r"(?:(?:o|os) )?iphones? \d{1,2}(?: pro(?: max)?| plus| mini| air| ?e)?"
            r"(?: (?:ou|e) (?:o )?(?:iphone )?\d{1,2}"
            r"(?: pro(?: max)?| plus| mini| air| ?e)?)+[?!.]*",
            _normalize(text),
        )
        if stock_options and len(_requested_iphone_model_keys(text)) > 1:
            quote = await self._try_product_availability(
                text,
                report_unavailable_models=True,
                offer_other_models=False,
            )
            if quote is not None:
                return protect_customer_decision(quote)

        pro_options = re.fullmatch(
            r"quais (?:sao )?as opcoes (?:de|do|dos) iphones? "
            r"(?P<first>1[0-9]) (?:e|ou) (?P<second>1[0-9])[?.,]* "
            r"pro (?:e|ou) pro max[?!.]*",
            _normalize(text),
        )
        if pro_options:
            models = "\n".join(
                f"iPhone {generation} {variant}"
                for generation in dict.fromkeys(pro_options.group("first", "second"))
                for variant in ("Pro", "Pro Max")
            )
            quote = await self._try_product_availability(
                f"{models}\nTem disponível?",
                report_unavailable_models=True,
                offer_other_models=False,
            )
            if quote is not None:
                return protect_customer_decision(quote)
        # A compact comparison shares its variant and capacity across the models.
        comparison = re.fullmatch(
            r"(?:(?:gostaria|queria) de saber |(?:qual|quais) (?:e |sao )?)?"
            r"(?:o |os )?(?:valor(?:es)?|precos?) (?:d[eo]s? )?(?:seus? )?"
            r"(?:iphones? )?(?P<first>1[0-9]) (?:ou|e) (?P<second>1[0-9]) "
            r"(?P<variant>pro(?: max)?|plus|mini|air) (?:de )?"
            r"(?P<capacity>\d+\s*(?:gb|tb))[?!.]*",
            _normalize(text),
        )
        if comparison:
            variant, capacity = comparison.group("variant", "capacity")
            quote = await self._try_product_availability(
                f"Valor do iPhone {comparison['first']} {variant} {capacity}\n"
                f"E o iPhone {comparison['second']} {variant} {capacity}?"
            )
            if quote is not None:
                return protect_customer_decision(quote)

    installment_request = text
    repeated_offer = re.fullmatch(
        r"(?:e\s+)?o\s+(?:iphone\s+)?(\d{1,2})\s+que\s+"
        r"(?:voce\s+|vc\s+)?me\s+mandou(?:\s+aqui)?[.!?]*",
        _normalize(text),
    )
    if repeated_offer:
        previous_request = next(
            (
                entry.get("content", "")
                for entry in reversed(history or [])
                if entry.get("role") == "user"
            ),
            "",
        )
        previous_models = _requested_iphone_model_keys(previous_request)
        if (
            len(previous_models) == 1
            and previous_models[0][0] == int(repeated_offer[1])
            and _is_specific_installment_request(previous_request)
        ):
            installment_request = previous_request

    if _is_specific_installment_request(installment_request):
        specific_installment_decision = await self._try_specific_installment(
            installment_request, history
        )
        if specific_installment_decision is not None:
            return protect_customer_decision(specific_installment_decision)

    if (
        not early_interpreter_attempted
        and self.turn_interpreter is not None
        and self.agent is not None
        and _should_use_turn_interpreter(interpretation_text, history)
    ):
        (
            turn_interpretation,
            ambiguous_agent_attempted,
            semantic_decision,
        ) = await self._try_semantic_response(text, history, image_description)
        if semantic_decision is not None:
            return semantic_decision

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

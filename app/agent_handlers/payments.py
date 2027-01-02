"""Payments response handlers for AgentService."""

from __future__ import annotations

from fractions import Fraction

from app.adapters.catalog_cache import (
    _matches_requested_apple_watch_model,
    _requested_apple_watch_model_keys,
    _split_colors,
)
from app.agent import (
    AgentDecision,
    Any,
    BOLETO_INSTALLMENT_REPLY,
    InventoryItem,
    PAYMENT_LINK_REPLY,
    PAYMENT_METHODS_REPLY,
    PAYMENT_ONLY_CREDIT_REPLY,
    _cash_price_quotes_from_history,
    _catalog_color_key,
    _catalog_battery_unit_selection_query,
    _catalog_families,
    _catalog_price_unit_selection_query,
    _extract_customer_financed_balance,
    _extract_entry_amount,
    _format_ambiguous_installment_decision,
    _has_explicit_sealed_condition,
    _has_installment_product_context,
    _has_installment_model_prompt,
    _has_product_reference,
    _has_recent_card_installment_simulation,
    _has_recent_catalog_sale_context,
    _has_recent_specific_installment_selection,
    _has_seminovo_reference,
    _installment_context_query,
    _is_boleto_payment_request,
    _is_both_unit_installment_request,
    _is_cash_discount_question,
    _is_cash_price_question,
    _is_credit_only_installment_question,
    _is_explicit_catalog_price_request,
    _is_full_installment_request,
    _is_generic_installment_count_question,
    _is_independent_payment_methods_request,
    _is_installment_budget_options_request,
    _is_installment_fee_inclusion_question,
    _is_installment_model_followup,
    _is_installment_offer_confirmation,
    _is_installment_rate_for_referenced_price,
    _is_installment_rate_question,
    _is_installment_selection_followup,
    _is_no_interest_installment_question,
    _is_payment_link_followup,
    _is_payment_link_request,
    _is_payment_methods_question,
    _is_photo_request,
    _is_price_validity_question,
    _is_product_availability_request,
    _is_rate_model_followup,
    _is_specific_installment_request,
    _is_short_interest_confirmation,
    _last_requested_installments,
    _multi_model_installment_queries,
    _normalize,
    _recent_installment_entry_amount,
    _requested_battery_health,
    _requested_catalog_colors,
    _requested_capacity_keys,
    _requested_installment_product_keys,
    _requested_installments,
    _requested_iphone_model_keys,
    _selected_catalog_option_context_for_installment,
    format_brl,
    format_installment_rates,
    format_installment_table,
    math,
    re,
    simulate_installment_balance,
    simulate_installment_table_with_entry,
)
from app.agent_rules.payments import (
    _ENTRY_K,
    _is_entry_amount_reply,
    _installment_condition_override,
    _parse_brl_amount,
    _parse_entry_amount,
    _percentage_entry_request,
    _has_entry_alternatives,
    _quoted_iphone_installment_request,
    _quoted_iphone_options,
    _recent_priced_catalog_options,
)
from app.installments import simulate_installment_table
from app.trade_in import trade_in_catalog_target, trade_in_em_andamento


async def _try_installment_requests(
    self,
    text: str,
    history: list[dict[str, str]] | None,
    *,
    quote_history: list[dict[str, str]] | None,
    image_description: str | None,
) -> AgentDecision | None:
    quoted = await self._try_quoted_iphone_installments(text, quote_history)
    if quoted is not None:
        return quoted

    if _is_installment_budget_options_request(text, history):
        budget_options = await self._try_product_availability(
            text, history=history, image_description=image_description,
        )
        if budget_options is not None:
            return budget_options

    entry = await self._try_entry_installment(text, quote_history)
    if entry is not None:
        return entry

    confirmation = await self._try_installment_offer_confirmation(text, history)
    if confirmation is not None:
        return confirmation

    count = await self._try_generic_installment_count_question(
        text, history, image_description=image_description,
    )
    if count is not None:
        return count

    return await self._try_combined_catalog_installment(
        text, history, image_description=image_description,
    )


def _condition_unavailable_installment_decision(
    result: dict[str, Any],
) -> AgentDecision | None:
    condition = result.get("condicao_solicitada")
    if condition not in {"used", "sealed"}:
        return None
    label = "seminovo" if condition == "used" else "novo lacrado"
    return AgentDecision(
        reply=(
            f"Não localizei um produto {label} com preço confirmado para simular "
            "o parcelamento. Se quiser, me diga outra capacidade ou modelo."
        ),
        confidence="medium",
    )


async def _try_quoted_iphone_installments(
    self, text: str, history: list[dict[str, str]] | None
) -> AgentDecision | None:
    if _is_half_pix_installment_request(text):
        return None

    quoted_offer = history[-1] if history and history[-1].get("whatsapp_quote") == "true" else None
    selection = _quoted_iphone_installment_request(text, history[:-1] if quoted_offer else history)
    if (
        selection is None
        and quoted_offer
        and not _requested_iphone_model_keys(text)
        and not _is_photo_request(text)
        and not _is_no_interest_installment_question(text)
        and not _is_payment_link_request(text)
        and not _is_boleto_payment_request(text)
        and _extract_entry_amount(text) is None
        and (
            _is_specific_installment_request(text)
            or _is_full_installment_request(text)
            or _is_installment_rate_question(text)
        )
    ):
        quoted_options = _quoted_iphone_options(quoted_offer["content"])
        if len(quoted_options) != 1:
            return None
        price, query, label = quoted_options[0]
        selection = (price, [(query, label)], False)
    if selection is None:
        return None

    price, options, comparison = selection
    method = getattr(self.cache, "simulate_all_installments", None)
    confirmed = []
    if callable(method):
        for query, label in options:
            try:
                result = await method(query)
            except Exception:
                continue
            if result.get("encontrado") and result.get("preco_avista_brl") == price:
                confirmed.append((label, result))

    if not confirmed:
        return AgentDecision(
            reply=(
                f"Não consegui confirmar o preço de {format_brl(price)} para as opções "
                "da lista. Qual modelo você quer que eu consulte?"
            ),
            confidence="medium",
        )

    if quoted_offer and len(options) == len(confirmed) == 1:
        return AgentDecision(
            reply=format_installment_table(confirmed[0][1]), confidence="high"
        )

    labels = "\n".join(f"• {label}" for label, _ in confirmed)
    intro = f"Opções com preço confirmado de {format_brl(price)} à vista:\n{labels}"
    if len(confirmed) > 1:
        intro += "\nComo o preço é igual, as parcelas são as mesmas."
    if len(confirmed) < len(options):
        intro += "\nAs demais opções da lista precisam de nova confirmação."
    if comparison and len(confirmed) > 1:
        return AgentDecision(reply=intro, confidence="high")

    table = format_installment_table(confirmed[0][1])
    _, _, details = table.partition("\n")
    return AgentDecision(reply=f"{intro}\n{details}", confidence="high")


async def _try_watch_color_and_installments(
    self, text: str, history: list[dict[str, str]] | None
) -> AgentDecision | None:
    normalized = _normalize(text)
    if not re.search(r"\b(?:que|qual|quais)\s+(?:a\s+)?cor(?:es)?\b", normalized):
        return None
    families = _catalog_families(text)
    if families and families != ("apple_watch",):
        return None
    models = _requested_apple_watch_model_keys(text, allow_bare=True)
    if not models:
        short = re.search(r"\b(se|series|ultra)\s+de\s+(\d{2})(?:\s*mm)?\b", normalized)
        if not short:
            return None
        family, size = short.groups()
        offer = next(
            (entry["content"] for entry in reversed(history or []) if entry.get("role") == "assistant"),
            "",
        )
        if _catalog_families(offer) != ("apple_watch",) or "R$" not in offer:
            return None
        offered_models = set()
        for line in offer.splitlines():
            if "R$" not in line:
                continue
            sizes = re.findall(r"\b(\d{2})\s*mm\b", _normalize(line))
            if sizes != [size]:
                continue
            for model_family, generation, _ in _requested_apple_watch_model_keys(
                line, allow_bare=True
            ):
                if model_family == family and generation:
                    offered_models.add((family, generation, size))
        models = tuple(offered_models)
    if len(models) != 1 or not models[0][1] or not models[0][2]:
        return None
    family, generation, size = models[0]
    model_name = {"se": "SE", "series": "Series", "ultra": "Ultra"}[family]
    label = f"Apple Watch {model_name} {generation} {size} mm"
    condition = "lacrado" if _has_explicit_sealed_condition(normalized) else "seminovo"
    explicit_condition = (
        _has_explicit_sealed_condition(normalized) != _has_seminovo_reference(normalized)
    )
    query = f"{label} {condition}" if explicit_condition else label
    try:
        candidates = await self.cache.search(query, limit=300)
    except Exception:
        candidates = []
    items = [
        item for item in candidates
        if _catalog_families(item.name) == ("apple_watch",)
        and _matches_requested_apple_watch_model(models, item)
    ]
    if not items:
        return AgentDecision(
            reply=f"Não consegui confirmar as cores e o preço atual do {label} no catálogo.",
            confidence="medium",
        )
    colors = list(dict.fromkeys(color for item in items for color in _split_colors(item)))
    details = (
        f"Cores cadastradas para o {label}: {', '.join(colors)}."
        if colors else f"A cor do {label} não está informada no catálogo."
    )
    if all(item.source == "google_sheets" for item in items):
        details += " As opções lacradas da planilha são por encomenda."
    prices = {item.price_brl for item in items}
    if None in prices or len(prices) != 1:
        followup = (
            "Qual opção você quer simular? O preço varia conforme a opção."
            if len(prices - {None}) > 1
            else "Preciso confirmar o preço da opção antes de simular o parcelamento."
        )
        return AgentDecision(reply=f"{details}\n\n{followup}", confidence="medium")
    table = format_installment_table(simulate_installment_table(items[0]))
    return AgentDecision(
        reply=f"{details}\n\nO total de cada opção já inclui os juros da máquina.\n\n{table}",
        confidence="high",
    )


async def _try_installment_rate_question(
    self,
    text: str,
    history: list[dict[str, str]] | None = None,
    *,
    image_description: str | None = None,
) -> AgentDecision | None:
    normalized = _normalize(text)
    if re.search(
        r"\b(?:adiant\w*|antecip\w*)\s+(?:(?:as|os|uma|duas|todas|umas|algumas|\d+)\s+)*parcelas?\b",
        normalized,
    ):
        return AgentDecision(
            reply=(
                "Se você antecipar as parcelas depois da compra, o desconto depende "
                "das condições do emissor do cartão. Antes de antecipar, confira "
                "no app do cartão ou com o emissor se haverá desconto e qual será o valor."
            ),
            confidence="high",
        )
    if not _is_installment_rate_question(text):
        return None
    if (
        not _is_no_interest_installment_question(text)
        and not _is_boleto_payment_request(text)
        and _extract_entry_amount(text) is None
    ):
        watch = await _try_watch_color_and_installments(self, text, history)
        if watch is not None:
            return watch
    if _is_specific_installment_request(text) and not _is_no_interest_installment_question(text):
        specific = await self._try_specific_installment(text, history)
        if specific is not None:
            return specific
    if (
        _is_installment_fee_inclusion_question(text)
        and _has_recent_card_installment_simulation(history)
    ):
        return AgentDecision(
            reply=(
                "Sim. Os valores parcelados da simulação já incluem a taxa de juros da "
                "máquina. O preço à vista aparece separado, e o total varia conforme "
                "a quantidade de parcelas."
            ),
            confidence="high",
        )
    if _has_recent_catalog_sale_context(history):
        selected_option = _selected_catalog_option_context_for_installment(text, history)
        method = getattr(self.cache, "simulate_all_installments", None)
        if selected_option is not None and callable(method):
            query, label = selected_option
            try:
                result = await method(query)
            except Exception:
                result = {}
            if result.get("encontrado"):
                return AgentDecision(
                    reply=(
                        f"Para {label}:\n\n{format_installment_table(result)}"
                    ),
                    confidence="high",
                )
            if result.get("ambiguo"):
                ambiguous = _format_ambiguous_installment_decision(result)
                if ambiguous is not None:
                    return ambiguous
    if (
        _is_installment_rate_for_referenced_price(text)
        and _has_recent_catalog_sale_context(history)
    ):
        method = getattr(self.cache, "simulate_all_installments", None)
        if callable(method):
            query = _installment_context_query(text, history)
            try:
                result = await method(query)
            except Exception:
                result = {}
            if result.get("encontrado"):
                return AgentDecision(
                    reply=format_installment_table(result),
                    confidence="high",
                )
    if image_description and _has_installment_product_context(image_description):
        reply = format_installment_rates(ask_for_model=False)
        if not _is_no_interest_installment_question(text):
            count = _requested_installments(image_description)
            term = f" em {count}x" if count is not None else ""
            reply += f"\nPosso simular o aparelho da imagem{term} com o preço atual."
        return AgentDecision(reply=reply, confidence="high")
    return AgentDecision(
        reply=format_installment_rates(
            ask_for_model=not _is_no_interest_installment_question(text)
            and not (
                _recent_installment_entry_amount(history) is not None
                and _has_recent_catalog_sale_context(history)
            )
        ),
        confidence="high",
    )

async def _try_generic_installment_count_question(
    self,
    text: str,
    history: list[dict[str, str]] | None,
    *,
    image_description: str | None = None,
) -> AgentDecision | None:
    if not _is_generic_installment_count_question(text):
        return None

    if _is_payment_link_followup(text, history):
        return await self._try_payment_link(text, history)

    product_context = "\n".join(
        part for part in (text, image_description) if part and part.strip()
    )
    contextual_query = _installment_context_query(product_context, history)
    requested_families = _catalog_families(contextual_query)
    single_product_key = _requested_installment_product_keys(contextual_query)
    family_has_model_key_without_capacity = requested_families in (
        ("macbook",),
        ("airpods",),
        ("apple_watch",),
    )
    has_single_product = (
        len(single_product_key) == 1
        and (
            len(_requested_capacity_keys(contextual_query)) == 1
            or (
                requested_families == ("iphone",)
                and _has_recent_specific_installment_selection(history)
            )
            or family_has_model_key_without_capacity
        )
    )
    if has_single_product:
        installment = await self._try_full_installment_table(
            text,
            history,
            image_description=image_description,
        )
        if installment is not None:
            return installment

    return AgentDecision(reply=PAYMENT_ONLY_CREDIT_REPLY, confidence="high")

async def _try_rate_model_followup(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    if not _is_rate_model_followup(text, history):
        return None
    specific = await self._try_specific_installment(text, history)
    if specific is not None:
        return specific
    return await self._try_full_installment_table(text, history)

async def _try_model_installment_followup(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    if not _is_installment_model_followup(text, history):
        return None
    return await self._try_full_installment_table(text, history)

async def _try_installment_offer_confirmation(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    if not _is_installment_offer_confirmation(text, history):
        return None

    entry_amount = _recent_installment_entry_amount(history)
    if entry_amount is not None:
        synthetic_request = (
            f"Simular as parcelas com entrada de {format_brl(entry_amount)}"
        )
        return await self._try_entry_installment(synthetic_request, history)

    return await self._try_full_installment_table("simular parcelamento", history)

async def _try_installment_unit_selection(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    if not history or history[-1].get("role") != "assistant":
        return None

    offer = _normalize(history[-1].get("content", ""))
    asks_which_unit = bool(
        re.search(r"\b(?:qual\s+delas|qual\s+das\s+duas|qual\s+unidade)\b", offer)
    )
    asks_to_simulate = bool(re.search(r"\b(?:simul\w*|parcel\w*)\b", offer))
    if not asks_which_unit or not asks_to_simulate:
        return None

    query = _catalog_battery_unit_selection_query(text, history)
    if query is None:
        query = _catalog_price_unit_selection_query(text, history)
    if not query:
        # Older prompts may list two identical offers. Keep their order for
        # ordinal replies, but treat matching battery rows as one quote.
        rows = [
            option
            for line in history[-1]["content"].splitlines()
            for option in _quoted_iphone_options(line)
        ]
        choice = _normalize(text).strip(" ?!.")
        ordinal = re.fullmatch(r"(?:a )?(primeira|segunda|terceira)(?: opcao)?", choice)
        if ordinal:
            index = ("primeira", "segunda", "terceira").index(ordinal[1])
            if index < len(rows):
                query = rows[index][1]
        elif re.fullmatch(r"\d{1,3}\s*%", choice):
            battery = int(choice.rstrip("%"))
            matches = {row for _, row, _ in rows if _requested_battery_health(row) == battery}
            if len(matches) == 1:
                query = matches.pop()
    if not query:
        return None

    method = getattr(self.cache, "simulate_all_installments", None)
    if not callable(method):
        return None
    try:
        result = await method(query)
    except Exception:
        return None
    if result.get("encontrado"):
        return AgentDecision(
            reply=format_installment_table(result),
            confidence="high",
        )
    if result.get("ambiguo"):
        return _format_ambiguous_installment_decision(result)

    models = _requested_iphone_model_keys(query)
    if models:
        number, variant = models[0]
        model = f"iPhone {number}" + (f" {variant.title()}" if variant else "")
    else:
        model = "essa unidade"
    battery = _requested_battery_health(query)
    battery_label = f" com bateria {battery:g}%" if battery is not None else ""
    return AgentDecision(
        reply=(
            f"Não encontrei preço confirmado para simular o {model}{battery_label} "
            "no momento."
        ),
        confidence="medium",
    )

async def _try_payment_link(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    if not (_is_payment_link_request(text) or _is_payment_link_followup(text, history)):
        return None
    reply = self.faq.get("link_pagamento") or PAYMENT_LINK_REPLY
    return AgentDecision(
        reply=self._append_delivery_or_pickup_info(reply, text),
        confidence="high",
    )

def _try_boleto_installment(self, text: str) -> AgentDecision | None:
    if not _is_boleto_payment_request(text):
        return None
    normalized = _normalize(text)
    has_installment_question = _requested_installments(text) is not None or bool(
        re.search(r"\bparcel\w*\b", normalized)
    )
    reply = BOLETO_INSTALLMENT_REPLY
    if not has_installment_question:
        reply = self.faq.get("pagamento") or BOLETO_INSTALLMENT_REPLY
    return AgentDecision(
        reply=self._append_delivery_or_pickup_info(reply, text),
        confidence="high",
    )

def _try_payment_methods(self, text: str) -> AgentDecision | None:
    normalized = _normalize(text)
    if (
        not _is_payment_link_request(text)
        and not _is_boleto_payment_request(text)
        and re.search(
            r"\b(?:pix|dinheiro|debito)\b.*"
            r"(?:\b(?:restante|resto|saldo)\b.*\bparcel\w*\b|"
            r"\bparcel\w*\b.*\b(?:restante|resto|saldo)\b)",
            normalized,
            flags=re.DOTALL,
        )
    ):
        return AgentDecision(
            reply=(
                "Sim. Você pode pagar uma parte à vista no PIX, em dinheiro ou no débito "
                "e parcelar o saldo no cartão de crédito em até 18x na máquina física."
            ),
            confidence="high",
        )
    if not _is_payment_methods_question(text):
        return None

    if _is_credit_only_installment_question(text):
        reply = PAYMENT_ONLY_CREDIT_REPLY
    else:
        reply = self.faq.get("pagamento") or PAYMENT_METHODS_REPLY
    if re.search(
        r"\b(?:dois|duas|2)\s+cartoes?(?:\s+de\s+credito)?\b",
        normalized,
    ) or "mais de um cartao" in normalized:
        reply = (
            "Sim 😊 Você pode usar dois cartões de crédito na mesma compra e completar o valor "
            f"com PIX, dinheiro ou cartão de débito. {reply}"
        )
    return AgentDecision(
        reply=self._append_delivery_or_pickup_info(reply, text),
        confidence="high",
    )


def _has_sealed_order_context(text: str, history: list[dict[str, str]] | None) -> bool:
    sealed_order = re.compile(r"\b(?:lacrad\w*|encomend\w*)\b")
    if sealed_order.search(_normalize(text)):
        return True

    for entry in reversed((history or [])[-8:]):
        content = entry.get("content", "")
        normalized = _normalize(content)
        if not normalized:
            continue
        if entry.get("role") == "user" and sealed_order.search(normalized):
            return True
        if entry.get("role") != "assistant" or not _has_product_reference(normalized):
            continue
        return bool(sealed_order.search(normalized))
    return False


def _try_sealed_order_payment(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    normalized = _normalize(text)
    asks_payment_process = bool(
        re.search(
            r"\bcomo\b.{0,45}\b(?:funcion\w*|pagamento|pagar)\b.{0,35}\b(?:pagamento|pagar)\b"
            r"|\b(?:pagamento|pagar)\b.{0,35}\b(?:como|funcion\w*)\b",
            normalized,
        )
    ) or (
        bool(re.search(r"\b(?:lacrad\w*|encomend\w*)\b", normalized))
        and _is_payment_methods_question(text)
    )
    if (
        _is_payment_link_request(text)
        or not asks_payment_process
        or not _has_sealed_order_context(text, history)
    ):
        return None

    order_information = self.faq.get("lacrados") or (
        "Os aparelhos novos lacrados são vendidos por encomenda, com prazo de "
        "entrega de 1 semana. A retirada pode ser feita pessoalmente no escritório, "
        "com horário marcado e pagamento na hora. Para envios, o pagamento deve ser "
        "antecipado antes do despacho."
    )
    payment_methods = self.faq.get("pagamento") or PAYMENT_METHODS_REPLY
    return AgentDecision(
        reply=f"{order_information}\n\n{payment_methods}",
        confidence="high",
    )

def _is_catalog_constraint_line(text: str) -> bool:
    normalized = _normalize(text)
    return bool(
        _requested_capacity_keys(text)
        or _requested_catalog_colors(text, [])
        or _has_explicit_sealed_condition(normalized)
        or _has_seminovo_reference(normalized)
    )


def _is_payment_followup_line(text: str) -> bool:
    return bool(
        _is_independent_payment_methods_request(text)
        or _is_payment_methods_question(text)
        or _is_payment_link_request(text)
        or _is_boleto_payment_request(text)
        or _is_full_installment_request(text)
        or _is_specific_installment_request(text)
        or _is_generic_installment_count_question(text)
    )


def _combined_catalog_query_for_payment_turn(
    text: str,
    history: list[dict[str, str]] | None,
) -> str | None:
    """Isolate catalog lines from WhatsApp batches that also ask about payment."""
    lines = [
        line.strip()
        for line in re.split(r"\r?\n|(?<=\?)\s+", text or "")
        if line.strip()
    ]
    catalog_indexes = {
        index
        for index, line in enumerate(lines)
        if (
            _is_product_availability_request(line, history=history)
            or _is_explicit_catalog_price_request(line)
        )
    }
    if catalog_indexes:
        selected_indexes = set(catalog_indexes)
        for catalog_index in catalog_indexes:
            for direction in (-1, 1):
                index = catalog_index + direction
                while 0 <= index < len(lines):
                    line = lines[index]
                    if _is_payment_followup_line(line):
                        index += direction
                        continue
                    if _is_catalog_constraint_line(line):
                        selected_indexes.add(index)
                        index += direction
                        continue
                    break
        return "\n".join(lines[index] for index in sorted(selected_indexes))
    if _is_explicit_catalog_price_request(text):
        return text
    return None


async def _try_combined_catalog_payment_methods(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    catalog_query = _combined_catalog_query_for_payment_turn(text, history)
    if (
        catalog_query is None
        or not _is_independent_payment_methods_request(text)
        or not _is_payment_methods_question(text)
    ):
        return None

    catalog_decision = await self._try_product_availability(
        catalog_query,
        history=history,
    )
    payment_decision = self._try_payment_methods(text)
    if catalog_decision is None or payment_decision is None:
        return None
    if catalog_decision.handoff:
        return catalog_decision

    catalog_reply = catalog_decision.reply.rstrip()
    requested = _requested_iphone_model_keys(catalog_query)
    if len(requested) > 1:
        mentioned = {
            model for line in catalog_reply.splitlines()
            for model in _requested_iphone_model_keys(line)
        }
        for number, variant in requested:
            if (number, variant) not in mentioned and mentioned.intersection(requested):
                label = f"iPhone {number} {variant.title()}".rstrip()
                catalog_reply += f"\nNão encontrei preço confirmado para o {label} nas condições pedidas."

    return AgentDecision(
        reply=f"{catalog_reply}\n\n{payment_decision.reply.strip()}",
        product_references=catalog_decision.product_references,
        image_urls=catalog_decision.image_urls,
        confidence="high",
    )

async def _try_combined_warranty_payment(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    payment_decision = self._try_payment_methods(text)
    if payment_decision is None:
        payment_decision = self._try_boleto_installment(text)
    if payment_decision is None:
        return None
    warranty_decision = await self._try_warranty(text, history)
    if warranty_decision is None:
        return None
    return AgentDecision(
        reply=f"{warranty_decision.reply.rstrip()} {payment_decision.reply.lstrip()}",
        confidence="high",
    )

def _try_price_policy(self, text: str) -> AgentDecision | None:
    if _is_cash_discount_question(text):
        reply = self.faq.get("desconto_pix") or (
            "Não há desconto no PIX; PIX, dinheiro e cartão de débito têm "
            "pagamento integral à vista, sem taxas."
        )
    elif _is_price_validity_question(text):
        reply = self.faq.get("preco") or (
            "Os preços podem ser alterados sem aviso prévio. A confirmação "
            "deve ser feita no momento do atendimento."
        )
    else:
        return None
    return AgentDecision(
        reply=self._append_delivery_or_pickup_info(reply, text),
        confidence="high",
    )

def _try_card_price_comparison(
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    normalized = _normalize(text)
    if not re.fullmatch(
        r"(?:(?:e )?no cartao(?: de (?:credito|debito))? )?"
        r"(?:fica|sai|e|da) (?:esse |este |o )?mesmo (?:valor|preco)"
        r"(?: no cartao(?: de (?:credito|debito))?)?[?.!]*",
        normalized,
    ) or "cartao" not in normalized:
        return None

    prices = _cash_price_quotes_from_history(history)
    if not prices and not _has_recent_catalog_sale_context(history):
        return None

    debit = "No débito, o valor à vista permanece o mesmo, sem taxa."
    credit = "No crédito, o total inclui a taxa da máquina, inclusive em 1x."
    if len(prices) == 1:
        cash_price = _parse_brl_amount(prices[0])
        if cash_price is not None and cash_price > 0:
            total = simulate_installment_balance(cash_price, 1)["valor_total_brl"]
            debit = f"No débito, fica {format_brl(cash_price)}, sem taxa."
            credit = f"No crédito em 1x na máquina, fica {format_brl(total)}, com a taxa incluída."

    if "debito" in normalized:
        return AgentDecision(reply=debit, confidence="high")
    if "credito" in normalized:
        return AgentDecision(reply=credit, confidence="high")
    return AgentDecision(reply=f"{debit} {credit}", confidence="high")


def _try_cash_price_followup(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    if not _is_cash_price_question(text) or not _has_recent_catalog_sale_context(history):
        return None

    prices = _cash_price_quotes_from_history(history)
    policy = self.faq.get("desconto_pix") or (
        "Não há desconto no PIX; PIX, dinheiro e cartão de débito têm "
        "pagamento integral à vista, sem taxas."
    )
    if len(prices) == 1:
        reply = f"À vista fica {prices[0]}. {policy}"
    elif prices:
        reply = (
            "À vista, os valores são os mesmos informados para cada opção: "
            f"{', '.join(prices)}. {policy}"
        )
    else:
        reply = (
            "À vista fica o mesmo valor informado para a opção do catálogo. "
            f"{policy}"
        )
    return AgentDecision(reply=reply, confidence="high")

async def _try_combined_catalog_installment(
    self,
    text: str,
    history: list[dict[str, str]] | None,
    *,
    image_description: str | None = None,
) -> AgentDecision | None:
    if _extract_entry_amount(text) is not None:
        return None
    if _is_payment_link_request(text) or _is_boleto_payment_request(text):
        return None
    if not _is_product_availability_request(text, history=history):
        return None
    if not (_is_full_installment_request(text) or _is_specific_installment_request(text)):
        return None

    if _is_installment_rate_question(text) and not _is_no_interest_installment_question(text):
        watch = await _try_watch_color_and_installments(self, text, history)
        if watch is not None:
            return watch

    availability = await self._try_product_availability(
        text,
        history=history,
        image_description=image_description,
    )
    if availability is None:
        return None

    installment = await self._try_specific_installment(text, history)
    if installment is None:
        installment = await self._try_full_installment_table(
            text,
            history,
            image_description=image_description,
        )
    if installment is None:
        return availability

    sections = [availability.reply]
    if re.search(r"\bpix\b", _normalize(text)):
        sections.append("Sim 😊 No PIX, o valor é o mesmo preço à vista informado acima.")
    sections.append(installment.reply)
    return AgentDecision(
        reply="\n\n".join(sections),
        product_references=availability.product_references,
        confidence="high",
    )

async def _try_multi_model_installment_tables(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    offered_options = _recent_priced_catalog_options(text, history)
    queries = offered_options or _multi_model_installment_queries(text, history)
    if not queries:
        return None
    method = getattr(self.cache, "simulate_all_installments", None)
    if not callable(method):
        return None

    sections: list[str] = []
    references: list[str] = []
    all_found = True
    for query in queries:
        try:
            result = await method(query)
        except Exception:
            return None
        if result.get("encontrado"):
            if offered_options:
                label = query.rsplit(" R$", 1)[0]
                result = {**result, "nome": label, "capacidade": None}
            sections.append(format_installment_table(result))
            continue
        if result.get("ambiguo"):
            ambiguous = _format_ambiguous_installment_decision(result)
            if ambiguous is not None:
                sections.append(ambiguous.reply)
                references.extend(ambiguous.product_references)
                all_found = False
                continue

        requested_model = _requested_iphone_model_keys(query)
        if requested_model:
            number, variant = requested_model[0]
            label = f"iPhone {number}" + (f" {variant.title()}" if variant else "")
        else:
            label = "esse modelo"
        sections.append(
            f"Não encontrei preço confirmado para simular o {label} no momento."
        )
        all_found = False

    return AgentDecision(
        reply="\n\n".join(sections),
        product_references=list(dict.fromkeys(references)),
        confidence="high" if all_found else "medium",
    )

async def _try_both_unit_installment_tables(
    self,
    text: str,
    history: list[dict[str, str]] | None,
    result: dict[str, Any],
) -> AgentDecision | None:
    if not _is_both_unit_installment_request(text, history):
        return None
    candidates = result.get("candidatos") or []
    if len(candidates) != 2 or any(not isinstance(item, dict) for item in candidates):
        return None

    references = [str(item.get("referencia") or "") for item in candidates]
    if not all(references) or len(set(references)) != 2:
        return None
    method = getattr(self.cache, "simulate_all_installments", None)
    if not callable(method):
        return None

    sections: list[str] = []
    for index, candidate in enumerate(candidates, start=1):
        name = str(candidate.get("nome") or "").strip()
        capacity = str(candidate.get("capacidade") or "").strip()
        condition = str(candidate.get("condicao") or "").strip()
        color = str(candidate.get("cor") or "").strip()
        battery = candidate.get("saude_bateria")
        price = candidate.get("preco_brl")
        if not name or not capacity or price is None:
            return None

        query_parts = [name, capacity, condition, color]
        if battery is not None:
            try:
                battery_value = float(battery)
            except (TypeError, ValueError):
                return None
            query_parts.append(f"bateria {battery_value:g}%")
        try:
            table = await method(" ".join(part for part in query_parts if part))
        except Exception:
            return None
        if not table.get("encontrado"):
            return None
        try:
            candidate_price = float(price)
            simulated_price = float(table.get("preco_avista_brl"))
        except (TypeError, ValueError):
            return None
        if not math.isclose(candidate_price, simulated_price, rel_tol=0.0, abs_tol=0.01):
            return None

        details = [name, capacity]
        if condition:
            details.append(condition.lower())
        if battery is not None:
            details.append(f"bateria {battery_value:g}%")
        details.append(format_brl(candidate_price))
        sections.append(
            f"Opção {index} — {' — '.join(details)}\n"
            f"{format_installment_table(table)}"
        )

    return AgentDecision(
        reply="\n\n".join(sections),
        product_references=references,
        confidence="high",
    )

async def _try_specific_installment(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    installments = _requested_installments(text)
    if installments is None:
        if not _is_installment_selection_followup(text, history):
            return None
        installments = _last_requested_installments(history)
    if installments is None:
        return None

    multiple_models = await self._try_multi_model_installment_tables(text, history)
    if multiple_models is not None:
        return multiple_models
    query = _installment_context_query(text, history)
    if not _has_installment_product_context(query):
        return None
    method = getattr(self.cache, "simulate_all_installments", None)
    if not callable(method):
        return None
    try:
        result = await method(query)
    except Exception:
        return None
    if result.get("encontrado"):
        return AgentDecision(
            reply=format_installment_table(result),
            confidence="high",
        )
    if result.get("ambiguo"):
        both_units = await self._try_both_unit_installment_tables(
            text,
            history,
            result,
        )
        if both_units is not None:
            return both_units
        condition_tables = await self._try_ambiguous_condition_installment_tables(
            query,
            result,
        )
        if condition_tables is not None:
            return condition_tables
        return _format_ambiguous_installment_decision(result)
    condition_unavailable = _condition_unavailable_installment_decision(result)
    if condition_unavailable is not None:
        return condition_unavailable
    if not result.get("ambiguo"):
        alternative = await self._try_unavailable_seminew_alternative(query)
        if alternative is not None:
            return alternative
        return None

async def _try_ambiguous_condition_installment_tables(
    self,
    query: str,
    result: dict[str, Any],
) -> AgentDecision | None:
    """Simulate both confirmed conditions when only condition is ambiguous."""
    candidates = result.get("candidatos") or []
    if len(candidates) != 2:
        return None

    normalized_query = _normalize(query)
    if _has_explicit_sealed_condition(normalized_query) or _has_seminovo_reference(
        normalized_query
    ):
        return None

    by_condition: dict[str, dict[str, Any]] = {}
    product_keys: set[tuple[str, str]] = set()
    for candidate in candidates:
        if not isinstance(candidate, dict):
            return None
        condition = _normalize(str(candidate.get("condicao") or ""))
        if _has_explicit_sealed_condition(condition):
            key = "lacrado"
        elif _has_seminovo_reference(condition):
            key = "seminovo"
        else:
            return None
        if key in by_condition:
            return None
        by_condition[key] = candidate
        name = _normalize(str(candidate.get("nome") or ""))
        capacity = _normalize(str(candidate.get("capacidade") or ""))
        if not name or not capacity:
            return None
        product_keys.add((name, capacity))

    if set(by_condition) != {"seminovo", "lacrado"} or len(product_keys) != 1:
        return None

    method = getattr(self.cache, "simulate_all_installments", None)
    if not callable(method):
        return None

    sections: list[str] = []
    for condition, label in (
        ("seminovo", "Opção seminova"),
        ("lacrado", "Opção novo lacrado por encomenda"),
    ):
        try:
            table = await method(f"{query}\n{condition}")
        except Exception:
            return None
        if not table.get("encontrado"):
            return None
        if condition == "seminovo":
            battery = by_condition[condition].get("saude_bateria")
            if battery is not None:
                label += f" (bateria {float(battery):g}%)"
        sections.append(
            f"{label}:\n"
            + format_installment_table(table)
        )

    return AgentDecision(
        reply="\n\n".join(sections),
        confidence="high",
    )

async def _try_full_installment_table(
    self,
    text: str,
    history: list[dict[str, str]] | None,
    *,
    image_description: str | None = None,
) -> AgentDecision | None:
    if not (
        _is_full_installment_request(text)
        or _is_rate_model_followup(text, history)
        or _is_installment_model_followup(text, history)
    ):
        return None
    multiple_models = await self._try_multi_model_installment_tables(text, history)
    if multiple_models is not None:
        return multiple_models
    method = getattr(self.cache, "simulate_all_installments", None)
    if not callable(method):
        return None
    product_context = "\n".join(
        part for part in (text, image_description) if part and part.strip()
    )
    query = _installment_context_query(product_context, history)
    try:
        result = await method(query)
    except Exception:
        return None
    if not result.get("encontrado"):
        if result.get("ambiguo"):
            both_units = await self._try_both_unit_installment_tables(
                text,
                history,
                result,
            )
            if both_units is not None:
                return both_units
            condition_tables = await self._try_ambiguous_condition_installment_tables(
                query,
                result,
            )
            if condition_tables is not None:
                return condition_tables
            return _format_ambiguous_installment_decision(result)
        condition_unavailable = _condition_unavailable_installment_decision(result)
        if condition_unavailable is not None:
            return condition_unavailable
        return await self._try_unavailable_seminew_alternative(
            query
        )
    reply = format_installment_table(result)
    if (
        _installment_condition_override(product_context) == "sealed"
        and result.get("fonte_preco") == "planilha BOT - novo lacrado"
    ):
        colors = _requested_catalog_colors(product_context, [])
        color = f" na cor {colors[0]}" if len(colors) == 1 and "__installment_color__:" in query else ""
        reply = f"Novo lacrado{color} por encomenda, com prazo de 1 semana.\n\n{reply}"
    return AgentDecision(reply=reply, confidence="high")

def _entry_quote_colors(option: str) -> set[str] | None:
    """Read the color field, not incidental color words elsewhere in the quote."""
    fields = re.split(r"\s+[—–-]\s+", option)
    if len(fields) >= 4:
        # Availability prints color before capacity; the entry reply reverses them.
        if _requested_capacity_keys(fields[2]):
            field = fields[1]
        elif _requested_capacity_keys(fields[1]):
            field = fields[2]
        else:
            return None
        return {
            _catalog_color_key(part)
            for part in re.split(r"[|/;,]", field)
            if _catalog_color_key(part)
        }
    return None


async def _compare_entry_on_quoted_units(
    cache: Any, query: str, text: str, entry_amount: float
) -> AgentDecision | None:
    # The contextual query may include the last availability message verbatim.
    # Its rows are alternatives, not a combined selection of color or battery.
    options = _quoted_iphone_options(query)
    models = _requested_iphone_model_keys(query)
    if len(options) < 2 or len(models) != 1:
        return None
    normalized = _normalize(text)
    if (
        _requested_catalog_colors(text, [])
        or _requested_capacity_keys(text)
        or _requested_battery_health(text) is not None
        or _has_seminovo_reference(normalized)
        or _has_explicit_sealed_condition(normalized)
        or re.search(r"\b(?:o|a|esse|essa)\s+de\s+r?\s*\$?\s*\d", normalized)
    ):
        return None
    list_products = getattr(cache, "list_available_products", None)
    if not callable(list_products):
        return None

    catalog = await list_products()
    count = _requested_installments(text) or 18
    normalized_options = [
        (_normalize(option), _entry_quote_colors(label)) for _, option, label in options
    ]
    lines: list[str] = []
    has_balance = False
    for group in ("seminovos", "lacrados_pronta_entrega", "lacrados"):
        for unit in catalog.get(group, []):
            if _requested_iphone_model_keys(unit["nome"]) != models:
                continue
            capacity = unit.get("capacidade") or ""
            raw_color = unit.get("cor") or " / ".join(unit.get("cores") or [])
            colors = [part.strip() for part in re.split(r"[|/;,]", raw_color) if part.strip()]
            condition = unit["condicao"]
            battery = unit.get("saude_bateria")
            capacity_keys = _requested_capacity_keys(capacity)
            matched_colors: set[str] = set()
            matched = False
            for option, quoted_colors in normalized_options:
                if (
                    _requested_capacity_keys(option) != capacity_keys
                    or _requested_battery_health(option) not in (None, battery)
                    or (_has_seminovo_reference(option) and group != "seminovos")
                    or (_has_explicit_sealed_condition(option) and group == "seminovos")
                ):
                    continue
                if quoted_colors is None:
                    # Some older offers were prose rather than structured rows.
                    normalized_option = _catalog_color_key(option)
                    quoted_colors = {
                        key
                        for color in colors
                        if (key := _catalog_color_key(color))
                        and re.search(rf"(?<!\w){re.escape(key)}(?!\w)", normalized_option)
                    }
                shared = {
                    color for color in colors if _catalog_color_key(color) in quoted_colors
                }
                if shared or not colors:
                    matched = True
                    matched_colors.update(shared)
            if not matched:
                continue
            color = " / ".join(dict.fromkeys(c for c in colors if c in matched_colors))
            prices = unit.get("precos_brl") or []
            if not prices:
                continue
            price = prices[0]
            details = [unit["nome"], capacity, color, condition]
            if group == "lacrados":
                details.append("por encomenda")
            if battery is not None:
                details.append(f"bateria {battery:g}%")
            details.append(format_brl(price))
            balance = round(price - entry_amount, 2)
            payment = simulate_installment_balance(balance, count)
            if payment.get("encontrado"):
                has_balance = True
                details.append(
                    f"saldo de {format_brl(balance)} em "
                    f"{count}x de {format_brl(payment['valor_parcela_brl'])}"
                )
            else:
                details.append("a entrada cobre o preço à vista")
            lines.append("• " + " — ".join(detail for detail in details if detail))

    if not lines:
        return AgentDecision(
            reply="Não consegui confirmar nenhuma das opções da lista no estoque atual.",
            confidence="medium",
        )
    entry = format_brl(entry_amount)
    if re.search(r"\bpix\b", normalized):
        entry += " no Pix"
    intro = f"Com {entry} de entrada, estas são as opções confirmadas:"
    if has_balance:
        intro = f"Sim, dá para dar {entry} de entrada e parcelar o saldo no cartão:"
    if _is_no_interest_installment_question(text):
        intro = f"{format_installment_rates(ask_for_model=False)}\n\n{intro}"
    return AgentDecision(reply=f"{intro}\n\n" + "\n".join(dict.fromkeys(lines)), confidence="high")


_HALF_PIX_MODEL_PROMPT = "Qual aparelho você quer simular?"


def _is_half_pix_installment_request(text: str) -> bool:
    normalized = _normalize(text)
    pix_half = r"\b(?:metade|50\s*%)\s*(?:(?:no|em|via|por)\s+)?pix\b"
    card_half = (
        r"\b(?:metade|50\s*%|(?:o\s+)?(?:restante|resto|saldo))\s*"
        r"(?:(?:no|em)\s+)?cartao\b(?!\s+(?:(?:de\s+)?debito|senff)\b)"
    )
    return bool(
        re.search(pix_half, normalized)
        and re.search(card_half, normalized)
        and not _is_payment_link_request(text)
        and not _is_boleto_payment_request(text)
    )


async def _try_half_pix_installment(
    self, text: str, history: list[dict[str, str]] | None
) -> AgentDecision | None:
    if not _is_half_pix_installment_request(text) and not (
        history
        and len(history) >= 2
        and history[-1].get("role") == "assistant"
        and history[-1].get("content", "").rstrip().endswith(_HALF_PIX_MODEL_PROMPT)
        and history[-2].get("role") == "user"
        and _is_half_pix_installment_request(history[-2].get("content", ""))
        and _has_installment_product_context(text)
        and _extract_entry_amount(text) is None
        and not _is_payment_link_request(text)
        and not _is_boleto_payment_request(text)
    ):
        return None

    if (
        history
        and history[-1].get("whatsapp_quote") == "true"
        and _has_installment_product_context(history[-1].get("content", ""))
    ):
        history = history[-1:]
    query = _installment_context_query(text, history)
    explanation = (
        "Você pode pagar metade do preço à vista no Pix. Os juros da máquina incidem "
        "só sobre a metade que vai no cartão de crédito e variam conforme o número de parcelas."
    )
    method = getattr(self.cache, "simulate_all_installments_with_half_entry", None)
    if callable(method) and _has_installment_product_context(query):
        result = await method(query)
        if result.get("encontrado"):
            entry = result["entrada_avista_brl"]
            capacity = result.get("capacidade") or ""
            name = f"{result['nome']} {capacity}".strip()
            lines = [
                explanation,
                "",
                f"{name} à vista: {format_brl(result['preco_total_brl'])}",
                f"Entrada no PIX: {format_brl(entry)}",
                f"Saldo no cartão antes dos juros: {format_brl(result['saldo_restante_brl'])}",
                "",
            ]
            for row in result["parcelas"]:
                total = entry + row["valor_total_brl"]
                lines.append(
                    f"{row['vezes']}x de {format_brl(row['valor_parcela_brl'])} "
                    f"(total com PIX {format_brl(total)})"
                )
            return AgentDecision(reply="\n".join(lines), confidence="high")
        ambiguous = _format_ambiguous_installment_decision(result)
        if ambiguous is not None:
            return ambiguous
        return AgentDecision(
            reply=f"{explanation} Não consegui confirmar o preço desse aparelho para simular.",
            confidence="medium",
        )
    return AgentDecision(
        reply=f"{explanation} {_HALF_PIX_MODEL_PROMPT}",
        confidence="high",
    )


_PERCENT_MODEL_PROMPT = "Para calcular a entrada e parcelar o saldo, qual é o modelo e a capacidade do aparelho?"


async def _try_percentage_entry(
    self, text: str, history: list[dict[str, str]] | None, quoted_offer: dict[str, str] | None
) -> AgentDecision | None:
    alternatives = _has_entry_alternatives(text, history)
    request = _percentage_entry_request(text, history)
    selection = None
    if not request and history and history[-1].get("role") == "assistant":
        offer = history[-1].get("content", "")
        pending = re.match(r"Simulação com ([\d,]+%|\d+/\d+) de entrada\n", offer)
        if pending and offer.endswith("Qual delas você quer simular?"):
            battery_choice = re.sub(r"\bbateria\s+(?=\d)", "", _normalize(text))
            selection = _catalog_battery_unit_selection_query(battery_choice, history) or (
                _catalog_price_unit_selection_query(text, history)
            )
            if selection:
                request = _percentage_entry_request(pending[1] + " de entrada", [])
    if (
        not request and history and len(history) >= 2
        and history[-1].get("role") == "assistant"
        and history[-1].get("content") == _PERCENT_MODEL_PROMPT
        and history[-2].get("role") == "user"
        and _has_installment_product_context(text)
        and _extract_entry_amount(text) is None
    ):
        previous = _percentage_entry_request(history[-2].get("content", ""), history[:-2])
        if previous:
            request = previous[0], text
    if (
        (not request and not alternatives) or _is_half_pix_installment_request(text)
        or _is_payment_link_request(text) or _is_boleto_payment_request(text)
        or trade_in_em_andamento(history) or trade_in_catalog_target(text, history)
        or re.search(r"\b(?:troca|trocar|troco|meu iphone)\b", _normalize(text))
    ):
        return None
    if alternatives:
        return AgentDecision(reply="Qual percentual pretende dar de entrada?", confidence="high")
    if request is None:
        return None
    percent, product_text = request
    if not 0 < percent < 100:
        return AgentDecision(
            reply="Para parcelar o saldo, use mais de 0% e menos de 100%. Quanto pretende dar de entrada?",
            confidence="high",
        )
    query = selection or _installment_context_query(product_text, [quoted_offer] if quoted_offer else history)
    simulate = getattr(self.cache, "simulate_all_installments_with_percentage_entry", None)
    if callable(simulate) and _has_installment_product_context(query):
        result = await simulate(query, percent)
        if isinstance(percent, Fraction) and percent.denominator != 1:
            label = str(percent / 100)
        else:
            label = f"{float(percent):g}%".replace(".", ",")
        header = f"Simulação com {label} de entrada\n\n"
        if result.get("encontrado"):
            return AgentDecision(
                reply=header + format_installment_table(result),
                confidence="high",
            )
        ambiguous = _format_ambiguous_installment_decision(result, include_condition=True)
        if ambiguous is not None:
            ambiguous.reply = header + ambiguous.reply
            return ambiguous
    return AgentDecision(
        reply=_PERCENT_MODEL_PROMPT,
        confidence="medium",
    )


async def _try_entry_installment(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    half_pix = await _try_half_pix_installment(self, text, history)
    if half_pix is not None:
        return half_pix

    request_text = text
    reply_amount = None
    if _is_entry_amount_reply(text, history):
        reply_amount = _parse_entry_amount(re.sub(r"^r\$\s*", "", _normalize(text).rstrip(".!").removesuffix(" de entrada")))
        request_text = "Simular entrada e parcelar o restante"
    # Resume an entry request left pending by the rate-only reply.
    if (
        re.fullmatch(r"(?:blz|beleza|ok|sim|pode sim|pode)[.!\s]*", _normalize(text))
        and history
        and len(history) >= 2
        and history[-1].get("role") == "assistant"
        and history[-1].get("content", "").strip()
        == format_installment_rates(ask_for_model=False)
        and history[-2].get("role") == "user"
    ):
        previous_request = history[-2].get("content", "")
        if _is_no_interest_installment_question(previous_request):
            request_text = previous_request

    if (
        _is_short_interest_confirmation(text)
        and history
        and history[-1].get("role") == "assistant"
        and _has_installment_model_prompt([history[-1]])
    ):
        previous_user_request = next(
            (
                item.get("content", "")
                for item in reversed(history[:-1])
                if item.get("role") == "user"
            ),
            "",
        )
        if (
            _extract_customer_financed_balance(previous_user_request) is not None
            and _extract_entry_amount(previous_user_request) is not None
        ):
            request_text = previous_user_request

    explicit_balance = _extract_customer_financed_balance(request_text)
    entry_amount = reply_amount if reply_amount is not None else _extract_entry_amount(request_text)
    if explicit_balance is not None and entry_amount is not None:
        balance, requested_count = explicit_balance
        if simulate_installment_balance(balance, requested_count).get("encontrado"):
            rows = [simulate_installment_balance(balance, count) for count in range(1, 19)]
            lines = [
                f"Entrada à vista: {format_brl(entry_amount)}",
                f"Saldo a parcelar no cartão: {format_brl(balance)}",
                "",
            ]
            for row in rows:
                card_total = row["valor_total_brl"]
                lines.append(
                    f"{row['vezes']}x de {format_brl(row['valor_parcela_brl'])} "
                    f"(cartão {format_brl(card_total)}, "
                    f"total com entrada {format_brl(entry_amount + card_total)})"
                )
            return AgentDecision(reply="\n".join(lines), confidence="high")

    if entry_amount is None:
        return None
    normalized = _normalize(request_text)
    has_installment_intent = (
        _requested_installments(request_text) is not None
        or _is_full_installment_request(request_text)
        or bool(
            re.search(
                r"\b(?:parcel\w*|quantas\s+vezes|fica\s+quanto|quanto\s+fica)\b",
                normalized,
            )
        )
    )
    if not has_installment_intent:
        return None

    # The abbreviated amount is not a product attribute (e.g. a 4K display).
    product_text = re.sub(
        rf"\b{_ENTRY_K}",
        lambda match: "" if _parse_entry_amount(match[0]) == entry_amount else match[0],
        request_text,
        flags=re.IGNORECASE,
    )
    query = _installment_context_query(product_text, history)
    try:
        comparison = await _compare_entry_on_quoted_units(
            self.cache, query, request_text, entry_amount
        )
        if comparison is not None:
            return comparison
        method = getattr(self.cache, "simulate_all_installments_with_entry", None)
        if not callable(method):
            return None
        result = await method(query, entry_amount)
        if result.get("encontrado"):
            reply = format_installment_table(result)
            if request_text == text and _is_no_interest_installment_question(text):
                reply = f"{format_installment_rates(ask_for_model=False)}\n\n{reply}"
            return AgentDecision(
                reply=reply,
                confidence="high",
            )
        if result.get("ambiguo"):
            candidates = result.get("candidatos") or []
            if candidates and all(isinstance(candidate, dict) for candidate in candidates):
                candidate_keys: set[tuple[str, str, str, float]] = set()
                for candidate in candidates:
                    try:
                        candidate_keys.add(
                            (
                                _normalize(str(candidate.get("nome") or "")),
                                _normalize(str(candidate.get("capacidade") or "")),
                                _normalize(str(candidate.get("condicao") or "")),
                                round(float(candidate["preco_brl"]), 2),
                            )
                        )
                    except (KeyError, TypeError, ValueError):
                        candidate_keys.clear()
                        break
                if len(candidate_keys) == 1:
                    candidate = candidates[0]
                    item = InventoryItem(
                        external_id=str(candidate.get("referencia") or "entry-installment"),
                        name=str(candidate["nome"]),
                        capacity=str(candidate["capacidade"]),
                        condition=str(candidate["condicao"]),
                        price_brl=float(candidate["preco_brl"]),
                    )
                    equivalent_result = simulate_installment_table_with_entry(
                        item,
                        entry_amount,
                    )
                    if equivalent_result.get("encontrado"):
                        return AgentDecision(
                            reply=format_installment_table(equivalent_result),
                            confidence="high",
                        )
            ambiguous_decision = _format_ambiguous_installment_decision(result)
            if ambiguous_decision is not None:
                return ambiguous_decision
    except Exception:
        return None
    return None


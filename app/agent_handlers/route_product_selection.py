"""Product selection stage of the ordered customer response pipeline."""

from __future__ import annotations

import re

from app.adapters.catalog_cache import (
    _requested_iphone_model_keys,
)
from app.agent import (
    CATALOG_BUDGET_OBJECTION_REPLY,
    CATALOG_BUYER_INTEREST_CLARIFICATION_REPLY,
    _is_available_list_request,
    _is_catalog_budget_objection,
    _is_catalog_buyer_interest,
    _is_sealed_catalog_list_request,
    _is_short_confirmation_of_catalog_alternative_offer,
    _is_specific_installment_request,
    _normalize,
)
from app.safety import protect_customer_decision
from app.schemas import AgentDecision


async def route_product_selection(self, text, history, image_description) -> AgentDecision | None:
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
    return None

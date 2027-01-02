"""Payments agent rules."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

from app.adapters.catalog_cache import (
    _canonicalize_reversed_iphone_models,
    _normalize_iphone_list_separators,
    _closed_iphone_model_range,
)
from app.agent import (
    AgentDecision,
    Any,
    _MODEL_PATTERN,
    _SHORT_IPHONE_MODEL_SELECTION_RE,
    _catalog_families,
    _catalog_color_key,
    _catalog_family,
    _customer_product_request_context_query,
    _has_explicit_sealed_condition,
    _has_product_reference,
    _has_recent_catalog_sale_context,
    _has_seminovo_reference,
    _iphone_variant_selection,
    _is_case_accessory_request,
    _is_explicit_catalog_price_request,
    _is_independent_payment_methods_request,
    _is_photo_request,
    _is_warranty_request,
    _model_key,
    _normalize,
    _recent_photographed_product,
    _requested_battery_health,
    _requested_capacity_keys,
    _requested_catalog_colors,
    _requested_ipad_model_keys,
    _requested_iphone_model_keys,
    _strip_unavailable_catalog_claims,
    _without_installment_count_list,
    format_brl,
    is_trade_in_request,
    re,
)

def _is_monthly_pix_request(text: str) -> bool:
    normalized = _normalize(text)
    if not re.search(r"\bpix\b", normalized):
        return False
    if re.search(r"\bparcel\w*\s+(?:no|via|pelo|por)\s+pix\b", normalized):
        return True
    if re.search(
        r"\b(?:restante|resto|saldo)\s+(?:no|em)\s+cartao\b",
        normalized,
    ) and _extract_entry_amount(text) is not None:
        return False
    return bool(
        re.search(r"\b(?:parcel\w*|pag(?:ar|ando|amento))\b", normalized)
        and re.search(r"\b(?:por mes|todo mes|todo dia\s+\d{1,2}|mensal\w*)\b", normalized)
    )


def _is_card_limit_objection(text: str) -> bool:
    return bool(re.search(
        r"\b(?:nao (?:tenho|tem) (?:limite(?: suficiente| no cartao| pra isso| nesse valor)?"
        r"(?=[,.!?]|$)|(?:cartao|carro) de credito)|"
        r"(?:meu |o )?limite (?:e baixo|nao (?:da|chega|cobre)))\b",
        _normalize(text),
    ))

def _is_credit_only_installment_question(text: str) -> bool:
    normalized = _normalize(text)
    if not normalized or "parcel" not in normalized:
        return False
    has_only_marker = bool(re.search(r"\b(?:apenas|somente|so)\b", normalized))
    has_credit_marker = bool(
        re.search(r"\b(?:cartao\s+de\s+credito|credito)\b", normalized)
    )
    return has_only_marker and has_credit_marker

def _is_boleto_payment_request(text: str) -> bool:
    normalized = _normalize(text)
    if not normalized or not re.search(r"\bboletos?\b", normalized):
        return False
    if re.search(
        r"\b(?:nao|nunca|jamais)\s+(?:quero|queria|pretendo)\s+"
        r"(?:(?:usar|pagar|trabalhar)(?:\s+(?:com|no|o))?\s+)?boletos?\b",
        normalized,
    ):
        return False
    if re.search(
        r"\b(?:nao|nunca|jamais)\b.{0,35}\b(?:no|por|via|pelo|em)\s+boleto\b",
        normalized,
    ):
        return False
    has_installment_question = _requested_installments(text) is not None or bool(
        re.search(r"\bparcel\w*\b", normalized)
    )
    has_payment_intent = bool(
        re.search(
            r"\b(?:aceit\w*|compr\w*|aprov\w*|pag\w*|quero|queria|gostaria|"
            r"posso|pode|tem|teria|consegu\w*)\b",
            normalized,
        )
        or re.search(r"\btrabalh\w*\s+com\s+(?:o\s+)?boleto\b", normalized)
    )
    has_store_sale_intent = bool(
        re.search(
            r"\b(?:(?:voce|voces)\s+|(?:a|na)\s+loja\s+)?vend(?:e|em|emos|endo)\b",
            normalized,
        )
    ) and not _is_warranty_request(text)
    return has_installment_question or has_payment_intent or has_store_sale_intent

def _is_contextual_boleto_followup(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    if not re.fullmatch(r"(?:e\s+)?como\s+funciona[?!.]*", _normalize(text)):
        return False

    customer_messages_after_boleto = 0
    for entry in reversed((history or [])[-8:]):
        if entry.get("role") != "user":
            continue
        customer_message = entry.get("content", "")
        if _is_boleto_payment_request(customer_message):
            return customer_messages_after_boleto <= 1
        customer_messages_after_boleto += 1
        if (
            customer_messages_after_boleto > 1
            or not _SHORT_IPHONE_MODEL_SELECTION_RE.fullmatch(
                _normalize(customer_message)
            )
        ):
            return False
    return False

def _is_payment_methods_question(text: str) -> bool:
    normalized = _normalize(text)
    if (
        not normalized
        or _is_payment_link_request(text)
        or (
            _is_explicit_catalog_price_request(text)
            and not _is_independent_payment_methods_request(text)
        )
    ):
        return False
    has_cash_method = bool(re.search(r"\b(?:pix|dinheiro|debito)\b", normalized))
    two_card_payment_question = bool(
        re.search(
            r"\b(?:passar|usar|pagar|dividir)\s+(?:(?:em|com)\s+)?"
            r"(?:dois|duas|2)\s+cartoes?\b",
            normalized,
        )
    )
    if any(
        marker in normalized
        for marker in (
            "simulacao",
            "simular",
            "quanto fica",
            "em quantas",
        )
    ):
        return False
    if (
        "parcel" in normalized
        and not has_cash_method
        and not _is_credit_only_installment_question(text)
        and not two_card_payment_question
    ):
        return False
    has_method = bool(re.search(r"\b(?:pix|dinheiro|debito|credito|cartao|cartoes)\b", normalized))
    has_generic_payment_method_phrase = bool(
        re.search(r"\b(?:forma[s]?|metodo[s]?|modelo[s]?|condicoes)\s+de\s+pagamento\b", normalized)
    )
    has_short_payment_question = bool(
        re.fullmatch(
            r"(?:e\s+)?(?:pagamento|pagamento\s+como\s+funciona|"
            r"como\s+funciona(?:\s+o)?\s+pagamento"
            r"(?:\s+(?:dele|dela|desse|dessa|deste|desta)"
            r"(?:\s+(?:aparelho|celular|iphone|modelo|produto))?)?)[?!.]*",
            normalized,
        )
    )
    if not has_method and not has_generic_payment_method_phrase and not has_short_payment_question:
        return False
    if has_cash_method and any(marker in normalized for marker in ("taxa", "taxas", "tarifa", "juros", "parcel")):
        return True
    has_request = any(
        phrase in normalized
        for phrase in (
            "forma de pagamento",
            "formas de pagamento",
            "metodo de pagamento",
            "metodos de pagamento",
            "aceita",
            "aceitam",
            "posso pagar",
            "pagar com",
            "pagamento",
            "completar o valor",
            "dar o valor",
        )
    )
    return (
        has_request
        or two_card_payment_question
        or _is_credit_only_installment_question(text)
        or re.fullmatch(r"(?:amanha )?(?:o )?pix funciona(?: amanha)?[?!.]*", normalized) is not None
        or normalized in {"pix", "dinheiro", "debito", "cartao", "cartao de debito"}
    )

def _is_cash_discount_question(text: str) -> bool:
    normalized = _normalize(text)
    if not normalized:
        return False
    has_cash_method = bool(
        re.search(r"\b(?:pix|dinheiro|debito|a\s+vista)\b", normalized)
    )
    has_discount_marker = bool(
        re.search(r"\b(?:desconto|desconta|descontar|abatimento|promocao)\b", normalized)
    )
    has_price_equivalence_marker = bool(
        re.search(r"\bmesmo\s+(?:valor|preco)\b", normalized)
    )
    return has_cash_method and (has_discount_marker or has_price_equivalence_marker)

def _is_cash_price_question(text: str) -> bool:
    normalized = _normalize(text)
    if not normalized or _is_cash_discount_question(text):
        return False
    has_cash_method = bool(
        re.search(r"\b(?:pix|dinheiro|debito|a\s+vista)\b", normalized)
    )
    asks_for_amount = bool(
        re.search(
            r"\b(?:quanto|valor|preco|custa\w*|fica\w*|sai\w*)\b",
            normalized,
        )
    )
    return has_cash_method and asks_for_amount

def _cash_price_quotes_from_history(
    history: list[dict[str, str]] | None,
) -> list[str]:
    if not _has_recent_catalog_sale_context(history):
        return []

    latest_catalog_reply = next(
        (
            entry.get("content", "")
            for entry in reversed(history or [])
            if entry.get("role") == "assistant"
            and entry.get("content")
            and _has_product_reference(_normalize(entry.get("content", "")))
        ),
        "",
    )
    if not latest_catalog_reply:
        return []

    lines = latest_catalog_reply.splitlines()
    item_price_lines = [
        line.split("|", 1)[0]
        for line in lines
        if re.search(r"\|\s*bat\s*:", line, flags=re.IGNORECASE)
        or re.match(r"^\s*[•*-]\s+.*\bR\$", line, flags=re.IGNORECASE)
    ]
    cash_price_lines = [
        line
        for line in lines
        if re.search(r"\b(?:preco|valor)\s+a\s+vista\b", _normalize(line))
    ]
    price_lines = item_price_lines or cash_price_lines
    price_pattern = re.compile(
        r"\br\$\s*(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d{2})?",
        flags=re.IGNORECASE,
    )
    matches = [
        re.sub(r"\s+", " ", match.group()).strip()
        for line in (price_lines or [latest_catalog_reply])
        for match in price_pattern.finditer(line)
    ]
    unique_prices: list[str] = []
    for price in matches:
        if price.casefold() not in {item.casefold() for item in unique_prices}:
            unique_prices.append(price)
    if price_lines:
        return unique_prices
    if len(unique_prices) == 1:
        return unique_prices
    return []

def _is_price_validity_question(text: str) -> bool:
    normalized = _normalize(text)
    if (
        not normalized
        or _is_explicit_catalog_price_request(text)
        or not re.search(r"\b(?:valor|preco|precos|cotacao)\b", normalized)
    ):
        return False
    return any(
        phrase in normalized
        for phrase in (
            "vale mais",
            "vale ainda",
            "ainda vale",
            "continua valendo",
            "continua esse valor",
            "continua o valor",
            "valor atual",
            "preco atual",
            "valor valido",
            "preco valido",
            "valor mudou",
            "preco mudou",
            "mudou o valor",
            "mudou o preco",
            "valor aumentou",
            "preco aumentou",
            "aumentou o valor",
            "aumentou o preco",
            "subiu o valor",
            "subiu o preco",
            "ainda esta valido",
            "ainda esta valendo",
        )
    ) or bool(re.search(r"\bnao\s+faz(?:em)?\s+mais\b", normalized))

def _is_payment_link_request(text: str) -> bool:
    normalized = _normalize(text)
    if not normalized:
        return False
    if re.fullmatch(
        r"(?:(?:voce|voces) )?(?:envia[m]?|manda[m]?) (?:o |um )?link[?!. ]*", normalized
    ):
        return True
    phrases = (
        "link pra pagar",
        "link para pagar",
        "link pra pagamento",
        "cartao de longe",
        "parcelamento a distancia",
        "parcelar a distancia",
        "cartao a distancia",
        "parcelado a distancia",
        "link de pagamento",
        "link para pagamento",
        "link do pagamento",
        "pagamento por link",
        "pagamento via link",
        "pagar por link",
        "pagar via link",
        "pagar com link",
        "pagar pelo link",
        "pagamento com link",
        "aceita link",
        "tem link",
        "por link",
        "gerar link",
        "gerar um link",
        "enviar link",
        "enviar um link",
        "mandar link",
        "mandar um link",
        "criar link",
        "criar um link",
        "cartao de credito online",
        "cartao online",
        "pagamento online",
        "cartao por pagamento online",
        "passar cartao por pagamento online",
        "passar cartao online",
        "credito online",
        "pagamento online por cartao",
        "pagamento online com cartao",
        "pagar online com cartao",
        "pagar com cartao online",
        "pagar por cartao online",
        "cartao de credito pela internet",
        "cartao pela internet",
        "pagamento pela internet",
    )
    return any(phrase in normalized for phrase in phrases)

def _has_payment_link_installment_context(history: list[dict[str, str]] | None) -> bool:
    """Recognize a prior assistant answer that already selected link payment."""
    for entry in reversed(history or []):
        if entry.get("role") != "assistant":
            continue
        normalized = _normalize(entry.get("content", ""))
        if not normalized or "link de pagamento" not in normalized:
            continue
        has_installment_table = bool(
            re.search(r"\b(?:1[0-2]|[1-9])\s*x\s+de\b", normalized)
        )
        if has_installment_table or "simulacao do parcelamento pelo link" in normalized:
            return True
    return False

def _is_payment_link_followup(text: str, history: list[dict[str, str]] | None) -> bool:
    """Keep link mode for a short installment question after its link table."""
    if _is_payment_link_request(text) or not _has_payment_link_installment_context(history):
        return False
    return (
        _requested_installments(text) is not None
        or _is_installment_rate_question(text)
        or _is_full_installment_request(text)
    )

def _is_installment_rate_question(text: str) -> bool:
    normalized = _normalize(text)
    if not normalized or _is_payment_link_request(text):
        return False
    if _asks_product_installment_limit(normalized) and re.search(
        r"\bcom (?:os )?juros(?: ja)?[?!.\s]*$", normalized
    ):
        return False
    if any(
        marker in normalized
        for marker in ("taxa de entrega", "taxa do frete", "frete", "motoboy", "sedex", "entrega")
    ):
        return False
    return any(
        marker in normalized
        for marker in ("taxa", "taxas", "juros", "tarifa")
    )

def _is_no_interest_installment_question(text: str) -> bool:
    normalized = _normalize(text)
    if not re.search(r"\bsem\s+juros?\b", normalized):
        return False
    return not re.search(r"\b(?:pix|dinheiro|debito)\b", normalized)

def _is_installment_fee_inclusion_question(text: str) -> bool:
    normalized = _normalize(text)
    if not _is_installment_rate_question(text) or _is_no_interest_installment_question(text):
        return False
    return bool(
        re.search(
            r"\b(?:isso|esse|essa|esses|essas|estes|estas|os\s+valores|as\s+parcelas|"
            r"a\s+tabela|o\s+valor|esse\s+total|essa\s+parcela)\b",
            normalized,
        )
    )

def _is_installment_rate_for_referenced_price(text: str) -> bool:
    """Recognize a machine-fee question that refers to a quoted catalog price."""
    if (
        not _is_installment_rate_question(text)
        or _is_no_interest_installment_question(text)
    ):
        return False
    if _customer_installment_price_reference(text) is not None:
        return True
    normalized = _normalize(text)
    return bool(
        re.search(
            r"\b(?:sob|sobre|para|com)\s+(?:esse|este|aquele)\s+(?:valor|preco)\b|"
            r"\b(?:nesse|neste|desse|deste|daquele)\s+(?:valor|preco)\b|"
            r"\bem\s+cima\s+(?:desse|deste|daquele)\s+(?:valor|preco)\b",
            normalized,
        )
    )

def _has_recent_card_installment_simulation(
    history: list[dict[str, str]] | None,
) -> bool:
    for entry in reversed(history or []):
        role = entry.get("role")
        normalized = _normalize(entry.get("content", ""))
        if role == "assistant":
            if (
                "parcelamento do " in normalized
                and "valores calculados para pagamento no cartao de credito" in normalized
                and "total r$" in normalized
            ):
                return True
            if (
                "taxa de juros da maquina" in normalized
                and "acrescimo varia" in normalized
                and "quantidade de parcelas" in normalized
            ):
                continue
            return False
        if role == "user" and not _is_installment_rate_question(entry.get("content", "")):
            return False
    return False

def _asks_product_installment_limit(normalized: str) -> bool:
    return bool(
        re.search(r"\bparcela(?:m)? ate quantas\b", normalized)
        and _has_product_reference(normalized)
    )


def _is_full_installment_request(text: str) -> bool:
    normalized = _normalize(text)
    if not normalized:
        return False
    if re.search(r"\b(?:[1-9]|1[0-8])\s*x\b", normalized):
        return False
    if re.search(r"\b(?:no )?parcelado (?:fica|ficaria|sai|sairia) quantos?\b", normalized):
        return True
    phrases = (
        "como fica o parcelamento",
        "como funciona o parcelamento",
        "como funciona as parcelas",
        "como funcionam as parcelas",
        "como fica parcelado",
        "quanto fica parcelado",
        "quanto fica o parcelamento",
        "quais sao as parcelas",
        "quais as parcelas",
        "quantas vezes",
        "me passa o parcelamento",
        "simulacao do parcelamento",
        "simulacao do parcelado",
        "simulacao de parcelamento",
        "simular o parcelamento",
        "simular parcelamento",
    )
    return _asks_product_installment_limit(normalized) or any(phrase in normalized for phrase in phrases)

def _is_generic_installment_count_question(text: str) -> bool:
    normalized = _normalize(text)
    asks_how_installments_work = bool(
        re.fullmatch(
            r"como funciona(?:m)? (?:as parcelas|(?:o )?parcelamento)"
            r"(?: de (?:voces|vcs))?[?!.]*",
            normalized,
        )
    )
    return bool(
        normalized
        and ("quantas vezes" in normalized or asks_how_installments_work)
        and re.search(r"\bparcel\w*\b", normalized)
        and not _has_product_reference(normalized)
        and not _is_payment_link_request(text)
        and not _is_boleto_payment_request(text)
    )

def _is_specific_installment_request(text: str) -> bool:
    normalized = _normalize(text)
    return _requested_installments(text) is not None and bool(
        re.search(
            r"\b(?:quanto|valor(?:es)?|parcela|parcelado|parcelamento|fica|simul\w*|"
            r"(?:faz(?:em)?|da)\s+em\s+\d{1,2}\s*(?:x|vezes))\b",
            normalized,
        )
    )

def _parse_brl_amount(raw_value: str) -> float | None:
    value = re.sub(r"[^0-9,.]", "", raw_value or "")
    if not value:
        return None
    if "," in value:
        value = value.replace(".", "").replace(",", ".")
    elif value.count(".") > 1:
        value = value.replace(".", "")
    elif "." in value:
        integer, fraction = value.split(".", 1)
        if len(fraction) == 3 and integer.isdigit():
            value = value.replace(".", "")
    try:
        amount = float(value)
    except ValueError:
        return None
    return amount if amount >= 0 else None

def _parse_budget_amount(raw_value: str) -> float | None:
    """Parse a price ceiling, accepting comma-separated thousands from customers."""
    # Brazilian currency uses two decimal places; three digits after a comma in
    # a budget ("3,200") therefore indicates a thousands separator.
    if re.fullmatch(r"\d+,\d{3}", raw_value or ""):
        return float(raw_value.replace(",", ""))
    return _parse_brl_amount(raw_value)

def _extract_budget_limit(text: str) -> float | None:
    """Extract a maximum price from a natural-language budget request."""
    normalized = _normalize(text)
    marker_pattern = re.compile(
        r"\b(?:ate(?!\s+la\b)|no maximo(?: de)?|maximo(?: de)?|na faixa de|faixa de|"
        r"orcamento(?: de)?|em torno de|cerca de|por volta de)\b",
    )
    iphone_model_range = _closed_iphone_model_range(normalized)
    range_span = iphone_model_range[0] if iphone_model_range else None
    latest_budget_limit = None
    for marker in marker_pattern.finditer(normalized):
        amount_match = re.search(
            r"(?:r\$\s*)?(?P<value>\d+(?:[.,]\d+)?)(?:\s*(?P<scale>mil|k))?",
            normalized[marker.end() :],
        )
        if not amount_match:
            continue
        amount_start = marker.end() + amount_match.start("value")
        if (
            range_span is not None
            and marker.start() == range_span.start("range_marker")
            and amount_start == range_span.start("end")
            and amount_match.group("value") == range_span["end"]
            and not amount_match.group("scale")
        ):
            # "do 14 até o 16" names a model range; its endpoint is not a
            # sixteen-real budget limit. Keep looking for a later price marker.
            continue

        amount = _parse_budget_amount(amount_match.group("value"))
        if amount is None:
            continue
        # Do not treat delivery deadlines, installment counts, or quantities as
        # prices. This matters when a previous catalog answer is part of the
        # follow-up context, for example: "entrega em até 1 semana".
        amount_end = marker.end() + amount_match.end()
        prefix = normalized[:amount_start]
        suffix = normalized[amount_end:]
        if re.search(r"\bdia\s+$", prefix) or re.match(
            r"\s*(?:/\s*\d{1,2}\b|de\s+(?:janeiro|fevereiro|marco|abril|maio|"
            r"junho|julho|agosto|setembro|outubro|novembro|dezembro)\b)",
            suffix,
        ):
            continue
        # A model generation is commonly written immediately after "iPhone" or
        # followed by its variant, as in "orçamento do iPhone 15 Pro Max". It is
        # a product reference, not a fifteen-real price limit.
        if re.search(r"\biphones?\s*$", prefix) or re.match(
            r"\s*(?:pro(?:\s+max)?|max|plus|mini|air|e)\b", suffix
        ):
            continue
        if re.match(
            r"\s*(?:x\b|semanas?\b|dias?\b|horas?\b|mes(?:es)?\b|"
            r"vez(?:es)?\b|parcelas?\b|unidades?\b|aparelhos?\b|"
            r"celulares?\b|telefones?\b|iphones?\b|gb\b|tb\b|%)",
            suffix,
        ):
            continue
        if amount_match.group("scale") and amount < 1000:
            amount *= 1000
        latest_budget_limit = amount
    return latest_budget_limit

def _extract_latest_budget_limit(text: str) -> float | None:
    """Return the latest ceiling from newline-delimited customer context."""
    latest_limit = None
    for customer_message in (text or "").splitlines():
        amount = _extract_budget_limit(customer_message)
        if amount is not None:
            latest_limit = amount
    return latest_limit

def _requested_device_quantity(text: str) -> int | None:
    normalized = _normalize(text)
    patterns = (
        r"\b(?:preciso|necessito|quero|vou comprar)\s+(?:de\s+)?"
        r"(?P<count>\d{1,2})\s+(?:aparelhos?|celulares?|telefones?|iphones?|unidades?)\b",
        r"\b(?P<count>\d{1,2})\s+(?:aparelhos?|celulares?|telefones?|iphones?|unidades?)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, normalized)
        if match:
            count = int(match.group("count"))
            if count > 0:
                return count
    return None

_ENTRY_HUNDREDS = {
    word: value * 100
    for value, word in enumerate(
        ("cem", "duzentos", "trezentos", "quatrocentos", "quinhentos",
         "seiscentos", "setecentos", "oitocentos", "novecentos"),
        start=1,
    )
}
_ENTRY_UNITS = {
    word: value for value, word in enumerate("um dois tres quatro cinco seis sete oito nove".split(), 1)
}
_ENTRY_UNITS.update(uma=1, duas=2)
_ENTRY_TEENS = {
    word: value for value, word in enumerate(
        "dez onze doze treze quatorze quinze dezesseis dezessete dezoito dezenove".split(), 10
    )
}
_ENTRY_TEENS["catorze"] = 14
_ENTRY_TENS = {
    word: value * 10 for value, word in enumerate(
        "vinte trinta quarenta cinquenta sessenta setenta oitenta noventa".split(), 2
    )
}
_ENTRY_WORDS = {**_ENTRY_UNITS, **_ENTRY_TEENS, **_ENTRY_TENS, **_ENTRY_HUNDREDS, "cento": 100}
_UNIT = rf"(?:{'|'.join(_ENTRY_UNITS)})"
_UNDER_100 = rf"(?:(?:{'|'.join(_ENTRY_TENS)})(?: e {_UNIT})?|{'|'.join(_ENTRY_TEENS)}|{_UNIT})"
_HUNDREDS = "|".join(word for word in _ENTRY_HUNDREDS if word != "cem")
_UNDER_1000 = rf"(?:cento e {_UNDER_100}|(?:{_HUNDREDS})(?: e {_UNDER_100})?|cem|{_UNDER_100})"
_ENTRY_SPOKEN = (
    rf"(?:(?:(?:\d+(?:[.,]\d+)?|{_UNDER_1000}) )?mil(?: e meio(?! a meio)| (?:e )?{_UNDER_1000})?|{_UNDER_1000})"
    r"(?: (?:real|reais))?\b"
)


_ENTRY_K = r"\d+(?:[.,]\d{1,3})?\s*k\b(?:\s+reais\b)?"


def _parse_entry_amount(raw_value: str) -> float | None:
    value = _normalize(raw_value)
    if re.fullmatch(_ENTRY_K, value):
        multiplier = value.partition("k")[0].strip().replace(",", ".")
        return float(Decimal(multiplier) * 1000)
    if not re.fullmatch(_ENTRY_SPOKEN, value):
        return _parse_brl_amount(raw_value)

    def word_sum(group: str) -> int:
        return sum(_ENTRY_WORDS[word] for word in group.split() if word != "e")

    value = re.sub(r" (?:real|reais)$", "", value)
    prefix, thousands, remainder = value.partition("mil")
    if not thousands:
        return float(word_sum(prefix))
    if prefix[:1].isdigit():
        multiplier = _parse_brl_amount(prefix)
        if multiplier is None:
            return None
        # "2000 mil" already spells out the thousands.
        if multiplier >= 1000 and not remainder:
            return multiplier
    else:
        multiplier = word_sum(prefix) if prefix else 1
    return multiplier * 1000 + (500 if remainder.strip() == "e meio" else word_sum(remainder))


_ENTRY_NUMBER = r"(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d{1,2})?"


def _is_entry_amount_reply(text: str, history: list[dict[str, str]] | None) -> bool:
    if not re.fullmatch(
        rf"(?:r\$\s*)?(?:{_ENTRY_K}|{_ENTRY_NUMBER}(?:\s*reais)?|{_ENTRY_SPOKEN})(?: de entrada)?[.!]?",
        _normalize(text).strip(),
    ):
        return False
    return _asked_for_entry(history)


def _asked_for_entry(history: list[dict[str, str]] | None) -> bool:
    if not history or history[-1].get("role") != "assistant":
        return False
    prompt = _normalize(history[-1].get("content", ""))
    return bool(
        re.search(
            r"\b(?:quanto|qual percentual|qual (?:(?:seria|sera|e) )?(?:o )?valor|que valor)\s+(?:voce\s+)?"
            r"(?:(?:pretende|quer|gostaria de|pode|vai|consegue|seria|sera|e)\s+)?"
            r"(?:(?:dar|pagar|colocar|deixar|oferecer)\s+)?"
            r"(?:de|da|como|a|na)\s+entrada(?: a vista| no pix| em dinheiro)?[?!.:\s]*$",
            prompt,
        )
    )


_PERCENT_VALUE = rf"(?<![\w.,])(-?\d+(?:[.,]\d+)?|zero|{_UNDER_1000})\s*(?:%|por\s*cento\b)"


_DENOMINATORS = {
    name: number for number, name in enumerate(
        "meio terco quarto quinto sexto setimo oitavo nono decimo".split(), 2
    )
}
_FRACTION_VALUE = (
    rf"(?<![\w/.,])(-?\d{{1,6}} */ *\d{{1,6}}|"
    rf"(?:zero|{_UNDER_1000}) (?:(?:{'|'.join(_DENOMINATORS)})s?|{_UNDER_1000} avos?))"
    r"(?![\w/]| */)"
)
_ENTRY_SHARE = rf"(?:{_PERCENT_VALUE}|{_FRACTION_VALUE})"


def _fraction_percentage(value: str) -> Fraction:
    if "/" in value:
        numerator, denominator = map(int, value.split("/"))
    elif value.endswith((" avo", " avos")):
        words = value.rsplit(" ", 1)[0]
        pair = re.fullmatch(rf"({_UNDER_1000}) ({_UNDER_1000})", words)
        if not pair:
            return Fraction(0)
        numerator, denominator = (int(_parse_entry_amount(word) or 0) for word in pair.groups())
    else:
        words, name = value.rsplit(" ", 1)
        numerator = int(_parse_entry_amount(words) or 0)
        denominator = _DENOMINATORS[name.removesuffix("s")]
    # Keep repeating percentages exact until the entry is rounded to cents.
    return Fraction(100 * numerator, denominator) if denominator else Fraction(0)


def _has_entry_alternatives(text: str, history: list[dict[str, str]] | None) -> bool:
    normalized = _normalize(text)
    return bool(
        " ou " in normalized
        and ("entrada" in normalized or "sinal" in normalized or _asked_for_entry(history))
        and re.search(rf"{_ENTRY_SHARE}\s+ou\s+{_ENTRY_SHARE}", normalized)
    )


def _percentage_entry_request(
    text: str, history: list[dict[str, str]] | None
) -> tuple[float | Fraction, str] | None:
    normalized = _normalize(text)
    half = re.fullmatch(
        r"(?:(?:a )?metade|meio a meio)(?P<entry> (?:de|como) entrada)?"
        r"(?: e parcelar (?:o )?(?:resto|restante|saldo))?[.!?]*",
        normalized,
    )
    if half and (half["entry"] or _asked_for_entry(history)):
        normalized = "50% de entrada"
    pending = _asked_for_entry(history)
    for match in re.finditer(_ENTRY_SHARE, normalized):
        before = normalized[:match.start()].strip()
        after = normalized[match.end():].strip(" .!?")
        if match[2]:
            after = re.sub(r"^do (?:valor|preco|total)(?: total)?\b", "", after).strip()
        if re.match(r"(?:(?:de|da) )?(?:desconto|bateria|juros|taxa|saude)\b", after):
            continue
        explicit = re.search(r"\b(?:entrada|sinal)(?: de| no valor de)?\s*:?$", before) or re.match(
            r"(?:(?:de|como) )?(?:entrada|sinal)\b", after
        )
        cash = re.match(r"(?:a ?vista|(?:no |via |em )?pix|em dinheiro)\b", after)
        if not (
            explicit
            or (pending and not before and (not after or re.match(r"e parcel\w*\b", after)))
            or (cash and (pending or re.search(r"\b(?:resto|restante|saldo)\b", after)))
        ):
            continue
        raw = match[1]
        if match[2]:
            percent = _fraction_percentage(match[2])
        elif raw == "zero":
            percent = 0.0
        elif raw.lstrip("-")[0].isdigit():
            percent = float(raw.replace(",", "."))
        else:
            percent = _parse_entry_amount(raw)
        if percent is not None:
            # Avoid interpreting the percentage as battery health or a model number.
            return percent, f"{before} {after} parcelar o restante"
    return None


def _extract_entry_amount(text: str) -> float | None:
    normalized = _normalize(text)
    amount = rf"(?:{_ENTRY_K}|{_ENTRY_SPOKEN}|{_ENTRY_NUMBER})"
    cash_marker = r"[aà]\s*vista\b"
    has_entry_marker = "entrada" in normalized or "sinal" in normalized
    if has_entry_marker:
        patterns = (
            rf"\b(?:entrada|sinal)\s*(?:{cash_marker}\s*)?(?:de|no valor de|:)??\s*(?:r\$\s*)?({amount})",
            rf"\b(?:r\$\s*)?({amount})\s*(?:de\s+)?(?:entrada|sinal)\b",
        )
    elif re.search(r"\b(?:restante|saldo|resto|falta)\b", normalized):
        # Some customers describe a cash down payment without calling it an
        # entry, e.g. "pagando 2mil à vista e parcelando o restante".
        patterns = (
            rf"\b(?:r\$\s*)?({amount})\s*{cash_marker}",
            rf"\b(?:r\$\s*)?({amount})\s+(?:em|no|via)\s+(?:dinheiro|pix)\b",
        )
    elif re.search(r"\b(?:parcel\w*|financi\w*)\b", normalized):
        # "Dando mil reais à vista e parcelando R$ 920 em 8x" describes a
        # cash entry even when the customer does not say "entrada" or
        # "restante".
        patterns = (
            rf"\b(?:dando|pagando|colocando|separando|depositando)\s+"
            rf"(?:r\$\s*)?({amount})\s*{cash_marker}",
        )
    else:
        return None
    for pattern in patterns:
        match = re.search(pattern, normalized)
        if match:
            # Articles in "uma entrada" and "entrada de um iPhone" are not prices.
            if re.match(r"\s*(?:/|k)", normalized[match.end(1):]) or re.match(
                _FRACTION_VALUE, normalized[match.start(1):]
            ):
                continue
            if match.group(1) in {"um", "uma"} or re.match(
                r"\s*(?:%|(?:por\s*cento|iphones?|aparelhos?|celulares?|parcelas?|vezes|x)\b)",
                normalized[match.end(1):],
            ):
                continue
            return _parse_entry_amount(match.group(1))
    return None


def _extract_customer_financed_balance(text: str) -> tuple[float, int] | None:
    """Read an explicit balance followed by the requested card term."""
    normalized = _normalize(text)
    amount = r"(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d{1,2})?"
    match = re.search(
        rf"\b(?:parcel\w*|financi\w*)\s+(?:o\s+)?"
        rf"(?:(?:saldo\s+restante|saldo|restante)\s+)?(?:de\s+)?"
        rf"(?:r\$\s*)?(?P<amount>{amount})\s+"
        rf"(?:em\s+)?(?P<count>1[0-8]|[1-9])\s*(?:x|parcelas?|vezes)\b",
        normalized,
    )
    if match is None:
        return None
    value = _parse_brl_amount(match.group("amount"))
    if value is None or value <= 0:
        return None
    return value, int(match.group("count"))


def _is_short_interest_confirmation(text: str) -> bool:
    return bool(
        re.fullmatch(
            r"(?:sim\s+)?com\s+(?:os\s+)?juros(?:\s+da\s+maquina)?[?!.\s]*",
            _normalize(text),
        )
    )


def _requested_installments(text: str) -> int | None:
    normalized = _normalize(text)
    for pattern in (r"\b(1[0-8]|[1-9])\s*x\b", r"\b(1[0-8]|[1-9])\s+vezes\b"):
        match = re.search(pattern, normalized)
        if match:
            return int(match.group(1))
    return None

def _extract_installment_budget(text: str) -> tuple[int, float] | None:
    """Extract a maximum monthly payment paired with an installment count."""
    normalized = _normalize(text)
    amount_pattern = r"(?:\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,]\d{1,2})?"
    count_pattern = r"(?P<count>1[0-8]|[1-9])\s*(?:x|parcelas?|vezes)\b"
    candidates: list[tuple[int, int, float]] = []
    for count_match in re.finditer(count_pattern, normalized):
        amount_match = re.match(
            rf"\s*(?:(?:de|por)\s*)?(?:(?:ate|no\s+maximo|maximo)\s*)?"
            rf"(?:(?:uns?|mais\s+ou\s+menos)\s*)?(?:r\$\s*)?"
            rf"(?P<amount>{amount_pattern})\b",
            normalized[count_match.end() :],
        )
        if amount_match:
            amount = _parse_brl_amount(amount_match.group("amount"))
            if amount is not None:
                candidates.append(
                    (count_match.start(), int(count_match.group("count")), amount)
                )

    reverse_pattern = re.compile(
        rf"\b(?:ate|no\s+maximo|maximo)\s*"
        rf"(?:(?:uns?|mais\s+ou\s+menos)\s*)?(?:r\$\s*)?"
        rf"(?P<amount>{amount_pattern})\s*(?:reais?\s*)?(?:em|no)?\s*"
        rf"{count_pattern}",
    )
    for reverse_match in reverse_pattern.finditer(normalized):
        amount = _parse_brl_amount(reverse_match.group("amount"))
        if amount is not None:
            candidates.append(
                (
                    reverse_match.start(),
                    int(reverse_match.group("count")),
                    amount,
                )
            )
    if not candidates:
        return None
    _position, count, amount = max(candidates, key=lambda candidate: candidate[0])
    return count, amount

def _is_installment_budget_options_request(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    """Recognize a product-selection request constrained by a monthly ceiling."""
    request_context = _customer_product_request_context_query(text, history)
    if _extract_installment_budget(request_context) is None:
        return False
    normalized_context = _normalize(request_context)
    normalized_current = _normalize(text)
    if not _has_product_reference(normalized_context):
        return False

    asks_for_options = bool(
        re.search(
            r"\b(?:qual|quais)\s+(?:(?:sao|as?)\s+)?"
            r"(?:opcoes?|alternativas?|modelos?|aparelhos?)\b",
            normalized_current,
        )
    )
    has_monthly_ceiling = bool(
        re.search(r"\b(?:ate|no\s+maximo|maximo|limite|orcamento|teto)\b", normalized_context)
    )
    has_purchase_intent = bool(
        re.search(r"\b(?:quero|queria|procuro|procurando|busco|buscando)\b", normalized_context)
    )
    asks_to_calculate = bool(
        re.search(r"\b(?:simula\w*|calcula\w*|quanto\s+(?:fica|custa))\b", normalized_current)
    )
    return asks_for_options or (has_monthly_ceiling and has_purchase_intent and not asks_to_calculate)

def _last_requested_installments(history: list[dict[str, str]] | None) -> int | None:
    for item in reversed(history or []):
        if item.get("role") != "user":
            continue
        requested = _requested_installments(item.get("content", ""))
        if requested is not None:
            return requested
    return None

def _is_both_unit_installment_request(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    recent_user_messages = [
        item.get("content", "").strip()
        for item in (history or [])
        if item.get("role") == "user" and item.get("content", "").strip()
    ][-8:]
    messages = [*recent_user_messages, text]
    explicitly_both = any(
        re.search(
            r"\b(?:os\s+dois|as\s+duas|esses?\s+dois|essas?\s+duas|"
            r"ambos|ambas|cada\s+um|cada\s+uma)\b",
            _normalize(message),
        )
        for message in messages
    )
    has_installment_context = bool(
        _has_installment_model_prompt(history)
        or _requested_installments(text) is not None
        or _last_requested_installments(history) is not None
        or _is_full_installment_request(text)
    )
    return explicitly_both and has_installment_context

def _is_installment_selection_followup(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    if _requested_installments(text) is not None:
        return True
    if _last_requested_installments(history) is None:
        return False
    normalized = _normalize(text)
    return any(
        marker in normalized
        for marker in ("bateria", "saude da bateria", "essa opcao", "essa unidade", "qual delas", "a de ", "o de ")
    )

def _has_installment_product_context(value: str) -> bool:
    normalized = _normalize(value)
    return bool(
        re.search(r"\b(?:iphones?|ipads?|macbooks?|airpods?|apple\s+watch)\b", normalized)
        or re.search(r"\b\d{1,2}\s*(?:e|pro|max|air|mini|plus)\b", normalized)
    )

def _has_installment_rate_prompt(history: list[dict[str, str]] | None) -> bool:
    return any(
        entry.get("role") == "assistant"
        and (
            "taxas do cartao na maquina fisica" in _normalize(entry.get("content", ""))
            or "cartao de credito pode ser parcelado somente na maquina fisica"
            in _normalize(entry.get("content", ""))
        )
        and "qual modelo" in _normalize(entry.get("content", ""))
        for entry in (history or [])
    )

def _is_rate_model_followup(text: str, history: list[dict[str, str]] | None) -> bool:
    if (
        _is_photo_request(text)
        or _is_installment_rate_question(text)
        or not _has_installment_rate_prompt(history)
    ):
        return False
    return _has_installment_product_context(text)

def _has_installment_model_prompt(history: list[dict[str, str]] | None) -> bool:
    """Recognize the assistant asking for the product to simulate."""
    for entry in reversed(history or []):
        if entry.get("role") != "assistant":
            continue
        normalized = _normalize(entry.get("content", ""))
        if not normalized or "capacidade" not in normalized:
            continue
        if not re.search(r"\bqu(?:al|ais)\b.{0,48}\b(?:modelos?|aparelhos?)\b", normalized):
            continue
        if any(marker in normalized for marker in ("simul", "parcel", "vezes")):
            return True
    return False

def _is_installment_offer_confirmation(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    normalized = _normalize(text)
    if not re.fullmatch(
        r"(?:sim|claro|claro que sim|pode|pode sim|pode ser|quero|quero sim|"
        r"sim por favor|pode por favor|claro pode)[?!.\s]*",
        normalized,
    ):
        return False
    if not history or history[-1].get("role") != "assistant":
        return False
    offer = _normalize(history[-1].get("content", ""))
    return bool(
        re.search(r"\b(?:simul\w*|parcel\w*)\b", offer)
        and re.search(r"\b(?:posso|quer|se quiser|se voce quiser|gostaria)\b", offer)
    )

def _recent_installment_entry_amount(
    history: list[dict[str, str]] | None,
) -> float | None:
    """Recover a confirmed cash entry for a just-accepted installment offer."""
    for item in reversed((history or [])[-12:]):
        content = item.get("content", "")
        if item.get("role") == "assistant":
            amount = _extract_entry_amount(content)
            if amount is not None:
                return amount
            normalized = _normalize(content)
            if _has_product_reference(normalized) and re.search(r"\br\s*\$", normalized):
                return None
        elif item.get("role") == "user":
            if _requested_installment_product_keys(content):
                return None
            amount = _extract_entry_amount(content)
            if amount is not None:
                return amount
    return None

def _history_installment_condition(
    text: str,
    history: list[dict[str, str]] | None,
) -> str | None:
    """Carry a customer's latest condition choice into a product follow-up."""
    normalized = _normalize(text)
    if _has_explicit_sealed_condition(normalized) or _has_seminovo_reference(normalized):
        return None

    current_models = _requested_iphone_model_keys(text)
    if not current_models:
        return None

    def history_model_keys(content: str) -> tuple[tuple[int | str, str], ...]:
        models = _requested_iphone_model_keys(content)
        if models:
            return models
        if _catalog_family(content) != "iphone":
            return ()
        fallback = _model_key(content)
        return (fallback,) if fallback is not None else ()

    history_models: tuple[tuple[int | str, str], ...] = ()
    selected_condition: str | None = None
    for item in history or []:
        content = item.get("content", "")
        item_models = history_model_keys(content)
        if item_models and item.get("role") == "user":
            history_models = item_models
            selected_condition = None
        elif item_models and not history_models:
            history_models = item_models
        if item.get("role") != "user":
            continue
        if _has_explicit_sealed_condition(_normalize(content)):
            selected_condition = "novo lacrado" if set(current_models) & set(history_models) else None
        elif _has_seminovo_reference(_normalize(content)):
            selected_condition = "seminovo" if set(current_models) & set(history_models) else None

    return selected_condition

def _is_installment_model_followup(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    """Continue an installment prompt unless the customer explicitly requests photos."""
    normalized = _normalize(text)
    refers_to_prior_photos = bool(
        re.search(r"\b(?:esses?|essas?|os?|as?)\s+(?:dois|duas)\s+", normalized)
        and re.search(r"\b(?:iphones?|aparelhos?|celulares?)\b", normalized)
        and re.search(r"\b(?:foto|fotos|imagem|imagens)\b", normalized)
        and not re.search(
            r"\b(?:manda|mande|mandar|envia|envie|enviar|mostra|mostrar|quero\s+ver|"
            r"tem|possui|disponivel)\b",
            normalized,
        )
    )
    return (
        (not _is_photo_request(text) or refers_to_prior_photos)
        and _has_installment_model_prompt(history)
        and _has_installment_product_context(text)
    )

def _format_ambiguous_installment_decision(
    result: dict[str, Any], *, include_condition: bool = False
) -> AgentDecision | None:
    candidates = result.get("candidatos") or []
    lines: list[str] = []
    references: list[str] = []
    for candidate in candidates[:3]:
        if not isinstance(candidate, dict):
            continue
        reference = str(candidate.get("referencia") or "")
        if reference and reference not in references:
            references.append(reference)
        name = str(candidate.get("nome") or "Produto")
        color = candidate.get("cor")
        capacity = candidate.get("capacidade")
        battery = candidate.get("saude_bateria")
        price = candidate.get("preco_brl")
        details = [name]
        if include_condition and candidate.get("condicao"):
            details.append(str(candidate["condicao"]))
        if color:
            details.append(str(color))
        if capacity:
            details.append(str(capacity))
        if battery is not None:
            details.append(f"bateria {float(battery):g}%")
        if price is not None:
            details.append(format_brl(float(price)))
        lines.append(" — ".join(details))
    if not lines:
        return None
    return AgentDecision(
        reply=(
            "Encontrei mais de uma unidade compatível:\n"
            + "\n".join(f"• {line}" for line in lines)
            + "\nQual delas você quer simular?"
        ),
        product_references=references,
        confidence="medium",
    )

def _strip_catalog_history_constraints(value: str) -> str:
    cleaned = re.sub(
        r"\b(?:lacrados?|nov[oa]s?|encomendas?|seminovos?|usados?|entregas?|pagamentos?|"
        r"parcel\w*|taxas?|juros|garantia|reserv\w*|endereco|horario|"
        r"nota\s+fiscal|catalogo)\b",
        " ",
        _normalize(value),
    )
    return re.sub(r"\s+", " ", cleaned).strip()

def _has_recent_specific_installment_selection(
    history: list[dict[str, str]] | None,
) -> bool:
    """Keep a customer's specific model choice across later delivery questions."""
    for item in reversed(history or []):
        if item.get("role") != "user":
            continue
        selection = item.get("content", "").strip()
        if not selection or is_trade_in_request(selection):
            continue
        models = _requested_iphone_model_keys(selection)
        if not models:
            continue
        if len(models) != 1:
            return False
        normalized = _normalize(selection)
        return bool(
            len(_requested_capacity_keys(selection)) == 1
            or _requested_battery_health(selection) is not None
            or _requested_catalog_colors(selection, [])
            or _has_explicit_sealed_condition(normalized)
            or _has_seminovo_reference(normalized)
        )
    return False

def _requested_installment_product_keys(value: str) -> tuple[str, ...]:
    """Return specific product models for catalog families with installment pricing."""
    families = _catalog_families(value)
    if len(families) != 1:
        return ()

    family = families[0]
    if family == "iphone":
        return tuple(str(model) for model in _requested_iphone_model_keys(value))
    if family == "ipad":
        return _requested_ipad_model_keys(value)

    patterns = {
        "macbook": (
            r"\bmacbooks?\s+(?:air|pro|neo)(?:\s+m\d+)?"
            r"(?:\s+\d{2}(?:\s*(?:inch|in|pol))?)?\b"
        ),
        "airpods": (
            r"\bair\s*pods?\s+(?:pro(?:\s+\d+)?|max(?:\s+\d+)?|"
            r"\d+(?:\s+(?:anc|usb\s*c))?)\b"
        ),
        "apple_watch": (
            r"\bapple\s+watch\s+(?:(?:series|se|ultra)\s+\d+|se|ultra)"
            r"(?:\s+\d{2}\s*mm)?\b"
        ),
    }
    pattern = patterns.get(family)
    if not pattern:
        return ()
    return tuple(
        dict.fromkeys(
            re.sub(r"\s+", " ", match.group(0)).strip()
            for match in re.finditer(pattern, _normalize(value))
        )
    )


def _installment_condition_override(text: str) -> str | None:
    """Keep an explicit condition in the current installment request authoritative."""
    normalized = _normalize(text)
    normalized = re.sub(
        r"\b(?:acompanha\w*|inclui\w*)\b(?:\s+\w+){0,8}\s+nov[oa]s?\b",
        " ",
        normalized,
    )
    normalized = re.sub(
        r"\b(?:cabos?|fontes?|carregador(?:es)?|acessorios?)\b"
        r"(?:\s+\w+){0,3}\s+nov[oa]s?\b",
        " ",
        normalized,
    )
    has_used = _has_seminovo_reference(normalized)
    has_sealed = _has_explicit_sealed_condition(normalized)
    if has_used != has_sealed:
        return "used" if has_used else "sealed"

    matches = list(
        re.finditer(
            r"\b(?P<used>seminov[oa]s?|semi\s+nov[oa]s?|usad[oa]s?)\b"
            r"|\b(?P<sealed>lacrad[oa]s?|nov[oa]s?|encomend[oa]s?)\b",
            normalized,
        )
    )
    if not matches:
        return None
    return "used" if matches[-1].group("used") else "sealed"

def _customer_installment_price_reference(text: str) -> float | None:
    """Recognize a price the customer is referring to in a follow-up."""
    normalized = _normalize(text)
    if not re.search(
        r"\br\s*\$|\bsem\s+juros?\b|\b(?:preco|valor|custa|custou)\b",
        normalized,
    ):
        return None

    amount_pattern = re.compile(
        r"(?<!\w)(?:r\s*\$\s*)?"
        r"(?P<amount>\d{1,3}(?:[.,]\d{3})*(?:,\d{2})?|\d{4,}(?:[.,]\d{2})?)"
        r"(?!\w)",
        flags=re.IGNORECASE,
    )
    for match in reversed(list(amount_pattern.finditer(text or ""))):
        amount = _parse_brl_amount(match.group("amount"))
        if amount is not None:
            return amount
    return None


_QUOTED_OPTION_AMOUNT = r"(?:\d{1,3}(?:\.\d{3})+|\d{3,})(?:,\d{2})?"
_QUOTED_PRICE_SELECTION = re.compile(
    rf"\b(?:esses|essas|estes|estas|os|as|aqueles|aquelas)"
    rf"\s+(?:dois\s+|duas\s+)?de\s+(?:r\s*\$\s*)?(?P<amount>{_QUOTED_OPTION_AMOUNT})\b"
)
_QUOTED_OPTION_PRICE = re.compile(
    rf"\br\s*\$\s*(?P<amount>{_QUOTED_OPTION_AMOUNT})\b",
    re.IGNORECASE,
)


def _quoted_iphone_options(
    offer: str, *, require_capacity: bool = True,
) -> list[tuple[float, str, str]]:
    """Read separately priced units from the latest structured catalog quote."""
    options: list[tuple[float, str, str]] = []
    model_heading = ""
    used_heading = False
    sealed_heading = False
    for line in offer.splitlines():
        line = line.strip()
        normalized = _normalize(line)
        if not line:
            continue
        price = _QUOTED_OPTION_PRICE.search(normalized)
        if not price:
            if _has_seminovo_reference(normalized) or _has_explicit_sealed_condition(normalized):
                used_heading = _has_seminovo_reference(normalized)
                sealed_heading = _has_explicit_sealed_condition(normalized)
                model_heading = ""
            elif _requested_iphone_model_keys(line) and not _requested_capacity_keys(line):
                model_heading = line
            continue
        if not re.match(r"^[-•*]", line) and not _requested_iphone_model_keys(line):
            continue
        label = re.sub(r"^[-•*\s]+", "", line)
        label = _QUOTED_OPTION_PRICE.sub("", label).strip(" :-—")
        label = re.sub(r"\s*[:—]\s*(?=\|)", " ", label)
        first_field = re.split(r"\s+[—–-]\s+", label, maxsplit=1)[0]
        if model_heading and not _requested_iphone_model_keys(first_field):
            # The quantity later in a grouped row can look like a bare model.
            # Keep the actual model heading separate from the color field.
            label = f"{model_heading} — {label}"
        if len(_requested_iphone_model_keys(label)) != 1:
            continue
        if require_capacity and len(_requested_capacity_keys(label)) != 1:
            continue
        amount = _parse_brl_amount(price.group("amount"))
        if amount is None:
            continue
        query = f"{label} R$ {price.group('amount')}"
        if used_heading and not _has_explicit_sealed_condition(_normalize(label)):
            query += " seminovo"
        if not require_capacity and sealed_heading and not _has_seminovo_reference(_normalize(label)):
            query += " lacrado"
        options.append((amount, query, label))
    return list(dict.fromkeys(options))


def _quoted_iphone_installment_request(
    text: str, history: list[dict[str, str]] | None
) -> tuple[float, list[tuple[str, str]], bool] | None:
    """Resolve a price-group request and its immediate comparison follow-ups."""
    normalized = _normalize(text)
    if (
        _is_photo_request(text)
        or _is_payment_link_request(text)
        or _is_boleto_payment_request(text)
        or _extract_entry_amount(text) is not None
    ):
        return None

    selection = _QUOTED_PRICE_SELECTION.search(normalized)
    explicit_simulation = _is_full_installment_request(text) or _is_specific_installment_request(text)
    if not selection and _requested_iphone_model_keys(text):
        return None
    comparison = bool(
        re.fullmatch(
            r"(?:ainda\s+)?(?:estou|to|fiquei)\s+na\s+duvida(?:\s+de\s+qual\s+"
            r"(?:dele[s]?|dela[s]?|escolher))?|"
            r"(?:quero|queria|gostaria de)\s+(?:ver\s+)?(?:para|pra)?\s*comparar(?:\s+no\s+caso)?",
            normalized.strip(" ?!."),
        )
    )
    variant_selection = re.search(
        r"\b(?:manda(?:r)?|envia(?:r)?|simula(?:r)?)\b.{0,20}"
        r"\b(?:do|da)\s+(?P<variant>plus|mini|pro(?:\s+max)?|air|normal)\s+"
        r"(?P<capacity>64|128|256|512|1024)\s*(?:gb)?\b",
        normalized,
    )
    if not (selection or comparison or variant_selection):
        return None

    recent_history = (history or [])[-12:]
    previous_selection = next(
        (
            match
            for entry in reversed(recent_history)
            if entry.get("role") == "user"
            for previous_text in (entry.get("content", ""),)
            if _is_specific_installment_request(previous_text) or _is_full_installment_request(previous_text)
            if (match := _QUOTED_PRICE_SELECTION.search(_normalize(previous_text)))
        ),
        None,
    )
    if not explicit_simulation and previous_selection is None:
        return None
    if (
        selection
        and not explicit_simulation
        and not _QUOTED_PRICE_SELECTION.fullmatch(normalized.strip(" ?!."))
    ):
        return None
    amount_match = selection or previous_selection
    if not amount_match:
        return None
    amount = _parse_brl_amount(amount_match.group("amount"))
    if amount is None:
        return None

    for entry in reversed(recent_history):
        if entry.get("role") != "assistant":
            continue
        options = _quoted_iphone_options(entry.get("content", ""))
        if not options:
            continue
        selected_options = [(query, label) for price, query, label in options if price == amount]
        if variant_selection:
            variant = variant_selection.group("variant")
            capacity = variant_selection.group("capacity") + "gb"
            selected_options = [
                (query, label)
                for query, label in selected_options
                if _requested_iphone_model_keys(query)[0][1] == ("" if variant == "normal" else variant)
                and _requested_capacity_keys(query) == (capacity,)
            ]
        return amount, selected_options, comparison
    return None

def _selected_price_from_installment_choice(text: str, offer: str) -> float | None:
    """Resolve a bare price only when it answers a recent unit-selection prompt."""
    normalized_offer = _normalize(offer)
    asks_which_unit = bool(
        re.search(
            r"\bqual\s+(?:delas|deles|das\s+duas|dos\s+dois|unidade|opcao)\b",
            normalized_offer,
        )
    )
    asks_to_simulate = bool(re.search(r"\b(?:simul\w*|parcel\w*)\b", normalized_offer))
    if not asks_which_unit or not asks_to_simulate:
        return None

    amount_pattern = re.compile(
        r"(?<!\w)(?:r\s*\$\s*)?"
        r"(?P<amount>\d{1,3}(?:[.,]\d{3})*(?:,\d{2})?|\d{4,}(?:[.,]\d{2})?)"
        r"(?!\w)",
        flags=re.IGNORECASE,
    )
    offer_price_pattern = re.compile(
        r"\br\s*\$\s*(?P<amount>\d{1,3}(?:[.,]\d{3})*(?:,\d{2})?|"
        r"\d{4,}(?:[.,]\d{2})?)",
        flags=re.IGNORECASE,
    )
    selected_amounts = {
        amount
        for match in amount_pattern.finditer(text or "")
        if (amount := _parse_brl_amount(match.group("amount"))) is not None
    }
    offered_amounts = {
        amount
        for match in offer_price_pattern.finditer(offer or "")
        if (amount := _parse_brl_amount(match.group("amount"))) is not None
    }
    matches = selected_amounts.intersection(offered_amounts)
    return next(iter(matches)) if len(matches) == 1 else None

def _selected_installment_offer_context(
    history: list[dict[str, str]] | None,
) -> str | None:
    """Resolve a quoted catalog price to the matching offer in recent history."""
    price_reference: tuple[int, float] | None = None
    for index in range(len(history or []) - 1, -1, -1):
        item = history[index]
        if item.get("role") != "user":
            continue
        content = item.get("content", "")
        amount = _customer_installment_price_reference(content)
        if amount is None:
            previous_offer = next(
                (
                    entry.get("content", "")
                    for entry in reversed((history or [])[:index])
                    if entry.get("role") == "assistant"
                ),
                "",
            )
            amount = _selected_price_from_installment_choice(content, previous_offer)
        if amount is not None:
            price_reference = (index, amount)
            break
    if price_reference is None:
        return None

    price_message_index, selected_price = price_reference
    if any(
        item.get("role") == "user"
        and _has_product_reference(_normalize(item.get("content", "")))
        for item in (history or [])[price_message_index + 1 :]
    ):
        return None

    price_pattern = re.compile(
        r"\br\s*\$\s*(?P<amount>\d{1,3}(?:[.,]\d{3})*(?:,\d{2})?|\d{4,}(?:[.,]\d{2})?)",
        flags=re.IGNORECASE,
    )
    for item in reversed((history or [])[:price_message_index]):
        if item.get("role") != "assistant":
            continue
        content = item.get("content", "")
        segments = re.split(r"\n+|(?<=[.!?])\s+|[;|]\s*|(?=•)", content)
        matching_segments: list[str] = []
        for segment in segments:
            if not _has_installment_product_context(segment):
                continue
            for match in price_pattern.finditer(segment):
                amount = _parse_brl_amount(match.group("amount"))
                if amount is not None and abs(amount - selected_price) < 0.01:
                    normalized_segment = _normalize(segment)
                    if normalized_segment not in {
                        _normalize(candidate) for candidate in matching_segments
                    }:
                        matching_segments.append(segment.strip())
        if matching_segments:
            if len(matching_segments) != 1:
                return None

            selected_segment = matching_segments[0]

            def keep_selected_price(match: re.Match[str]) -> str:
                amount = _parse_brl_amount(match.group("amount"))
                if amount is not None and abs(amount - selected_price) < 0.01:
                    return match.group(0)
                return ""

            selected_context = price_pattern.sub(keep_selected_price, selected_segment)
            return re.sub(r"\s+", " ", selected_context).strip()
    return None


def _selected_catalog_option_context_for_installment(
    text: str,
    history: list[dict[str, str]] | None,
) -> tuple[str, str] | None:
    """Resolve a color/capacity/battery choice against a recent priced offer."""
    requested_colors = _requested_catalog_colors(text, [])
    requested_capacities = _requested_capacity_keys(text)
    requested_battery = _requested_battery_health(text)
    if (
        len(requested_colors) > 1
        or len(requested_capacities) > 1
        or not (requested_colors or requested_capacities or requested_battery is not None)
    ):
        return None

    requested_models = _requested_iphone_model_keys(text)
    if len(requested_models) > 1:
        return None
    current_condition = _installment_condition_override(text)

    for entry in reversed((history or [])[-8:]):
        if entry.get("role") != "assistant":
            continue
        offer = entry.get("content", "")
        models = _requested_iphone_model_keys(offer)
        if not _has_product_reference(_normalize(offer)):
            continue

        option_lines = [
            re.sub(r"^\s*[-•*]\s*", "", line).strip()
            for line in offer.replace("\r", "").split("\n")
            if re.search(r"\br\s*\$", line, flags=re.IGNORECASE)
        ]
        if not models and current_condition:
            models = tuple(dict.fromkeys(
                model
                for option in option_lines
                for model in _requested_iphone_model_keys(option)
            ))
        if len(models) != 1:
            continue
        if requested_models and requested_models[0] != models[0]:
            return None
        if not option_lines:
            return None

        offer_capacities = _requested_capacity_keys(offer)
        offer_is_used = _has_seminovo_reference(_normalize(offer))
        offer_is_sealed = _has_explicit_sealed_condition(_normalize(offer))
        mixed_offer = offer_is_used and offer_is_sealed
        if mixed_offer and current_condition is None:
            return None

        matching_options: list[str] = []
        for option in option_lines:
            option_colors = _requested_catalog_colors(option, [])
            option_capacities = _requested_capacity_keys(option)
            option_battery = _requested_battery_health(option)
            if mixed_offer and _installment_condition_override(option) != current_condition:
                continue
            if requested_colors and not any(
                re.search(rf"(?<!\w){re.escape(_catalog_color_key(color))}(?!\w)", _catalog_color_key(option_color))
                for color in requested_colors
                for option_color in option_colors
            ):
                continue
            if requested_capacities and requested_capacities[0] not in (
                option_capacities or offer_capacities
            ):
                continue
            if requested_battery is not None and option_battery != requested_battery:
                continue
            matching_options.append(option)

        if len(matching_options) != 1:
            return None

        option = matching_options[0]
        if mixed_offer:
            offer_is_used = current_condition == "used"
            offer_is_sealed = current_condition == "sealed"
        current_is_used = _has_seminovo_reference(text)
        current_is_sealed = _has_explicit_sealed_condition(text)
        if (current_is_used and offer_is_sealed) or (current_is_sealed and offer_is_used):
            return None
        condition = (
            "seminovo" if current_is_used or offer_is_used
            else "novo lacrado" if current_is_sealed or offer_is_sealed
            else ""
        )

        number, variant = models[0]
        model = f"iPhone {number}" + (f" {variant.title()}" if variant else "")
        option_capacities = _requested_capacity_keys(option)
        selected_capacity = (
            option_capacities[0]
            if len(option_capacities) == 1
            else offer_capacities[0]
            if len(offer_capacities) == 1
            else requested_capacities[0]
            if requested_capacities
            else None
        )
        option_colors = _requested_catalog_colors(option, [])
        selected_color = (
            requested_colors[0] if requested_colors
            else option_colors[0] if len(option_colors) == 1
            else None
        )
        selected_battery = _requested_battery_health(option)
        details = [model]
        if condition:
            details.append(condition)
        if selected_color:
            details.append(selected_color)
        if selected_capacity:
            details.append(selected_capacity.upper())
        if selected_battery is not None:
            details.append(f"bateria {selected_battery:g}%")
        label = ", ".join(details)
        query = " ".join(details) + "\n" + option
        return query, label
    return None

def _bare_iphone_model_in_installment_question(
    text: str,
    history: list[dict[str, str]] | None,
) -> str | None:
    """Resolve an abbreviated model only when a recent iPhone offer anchors it."""
    normalized = _normalize(text)
    if (
        not _is_specific_installment_request(text)
        or re.search(r"\biphones?\b", normalized)
        or any(family != "iphone" for family in _catalog_families(normalized))
    ):
        return None

    match = re.search(
        r"\b(?:do|no|para\s+o)\s+(?P<number>1[0-8])\s+parcel\w*\b"
        r"|\b(?:o|do|no|para\s+o)\s+(?P<selection>1[0-8])\b"
        r"(?=[^?\n]{0,60}\b(?:faz(?:em)?|da)\s+em\s+\d{1,2}\s*(?:x|vezes)\b)",
        normalized,
    )
    if match is None:
        return None

    requested_model = (int(match.group("number") or match.group("selection")), "")
    for item in reversed(history or []):
        if item.get("role") != "assistant":
            continue
        content = item.get("content", "")
        if _catalog_family(content) != "iphone":
            continue
        offered_models = _requested_iphone_model_keys(content)
        if not offered_models:
            continue
        if requested_model in offered_models:
            return f"iPhone {requested_model[0]}"
        return None
    return None

def _installment_context_query(
    text: str,
    history: list[dict[str, str]] | None,
    *,
    strip_assistant_constraints: bool = False,
) -> str:
    # An explicit product in the current message is the strongest context.
    # Do not append an older catalog answer: its last listed model can make a
    # follow-up such as "Do iPhone 12" inherit an unrelated iPhone XR.
    current = text.strip()
    abbreviated_model = _bare_iphone_model_in_installment_question(current, history)
    if abbreviated_model:
        current = f"{abbreviated_model}\n{current}"
    current_capacity_keys = _requested_capacity_keys(current)
    current_models = _requested_iphone_model_keys(current)
    if (
        _is_specific_installment_request(current)
        and len(current_models) == 1
        and not current_capacity_keys
        and not _requested_catalog_colors(current, [])
        and _requested_battery_health(current) is None
        and not _has_explicit_sealed_condition(current)
        and not _has_seminovo_reference(current)
    ):
        for item in reversed((history or [])[-8:]):
            offer = item.get("content", "")
            if item.get("role") != "assistant" or not _requested_iphone_model_keys(offer):
                continue
            options = [
                line.strip(" •-*")
                for line in _strip_unavailable_catalog_claims(offer).splitlines()
                if _requested_iphone_model_keys(line) == current_models
                and len(_requested_capacity_keys(line)) == 1
                and re.search(r"\br\s*\$", line, flags=re.IGNORECASE)
            ]
            if len(options) == 1:
                option = options[0]
                return "\n".join(
                    part for part in (option, current, _history_installment_condition(current, history))
                    if part
                )
            break
    current_capacity_hint = (
        f"capacidade solicitada: {current_capacity_keys[0]}"
        if len(current_capacity_keys) == 1
        else ""
    )

    def include_current_condition(query: str) -> str:
        condition = _installment_condition_override(current)
        if condition is None:
            return query
        return f"{query.rstrip()}\n__installment_condition_override__: {condition}"

    product_reference_text = _without_installment_count_list(_normalize(current))
    current_families = _catalog_families(product_reference_text)
    latest_history_families = next(
        (
            families
            for item in reversed(history or [])
            if item.get("content", "").strip()
            for families in (_catalog_families(item.get("content", "")),)
            if families
        ),
        (),
    )
    changed_product_family = bool(
        current_families
        and latest_history_families
        and current_families != latest_history_families
    )
    has_specific_product = bool(
        _requested_installment_product_keys(product_reference_text)
        or _requested_iphone_model_keys(product_reference_text)
        or (current_capacity_keys and _has_product_reference(product_reference_text))
        or changed_product_family
    )
    if has_specific_product or _is_case_accessory_request(current):
        history_condition = _history_installment_condition(current, history)
        return include_current_condition(
            "\n".join(
                part for part in (current_capacity_hint, current, history_condition) if part
            ).strip()
        ).strip()

    selected_colors = _requested_catalog_colors(current, [])
    if _installment_condition_override(current) and len(selected_colors) == 1:
        selected_option = _selected_catalog_option_context_for_installment(current, history)
        if selected_option is not None:
            return include_current_condition(
                f"{selected_option[0]}\n__installment_color__: {_catalog_color_key(selected_colors[0])}"
            )

    selected_offer = _selected_installment_offer_context(history)
    if selected_offer:
        return include_current_condition(
            "\n".join(
                part for part in (current_capacity_hint, selected_offer, current) if part
            ).strip()
        ).strip()

    # A customer may select one unit from a broad offer, ask about delivery,
    # then ask for installments. Keep that selection ahead of the older list.
    # A later quote for another model supersedes an older detailed request.
    latest_offer_models = ()
    for index in reversed(range(len(history or []))):
        item = history[index]
        if item.get("role") == "assistant" and not latest_offer_models:
            offer = _strip_unavailable_catalog_claims(item.get("content", ""))
            if "R$" in offer:
                latest_offer_models = _requested_iphone_model_keys(offer)
        if item.get("role") != "user":
            continue
        customer_context = item.get("content", "").strip()
        if not customer_context or is_trade_in_request(customer_context):
            continue
        if index and history[index - 1].get("role") == "assistant":
            customer_context = _iphone_variant_selection(
                customer_context, history[index - 1].get("content", "")
            ) or customer_context
        selected_models = _requested_iphone_model_keys(customer_context)
        if len(selected_models) != 1:
            continue
        if latest_offer_models and selected_models[0] not in latest_offer_models:
            break
        normalized_selection = _normalize(customer_context)
        # Asking for both conditions is a comparison, not a unit selection.
        selected_one_condition = (
            _has_explicit_sealed_condition(normalized_selection)
            != _has_seminovo_reference(normalized_selection)
        )
        has_selection_detail = (
            len(_requested_capacity_keys(customer_context)) == 1
            or _requested_battery_health(customer_context) is not None
            or bool(_requested_catalog_colors(customer_context, []))
            or selected_one_condition
        )
        if not has_selection_detail:
            continue
        history_condition = _history_installment_condition(customer_context, history)
        selected_capacity_keys = _requested_capacity_keys(customer_context)
        assistant_context = next(
            (
                entry.get("content", "")
                for entry in reversed(history or [])
                if entry.get("role") == "assistant"
                and re.search(
                    r"\b(?:iphone|ipad|produto)\w*\b",
                    _normalize(entry.get("content", "")),
                )
            ),
            "",
        )
        assistant_capacity_keys = _requested_capacity_keys(assistant_context)
        if (
            not _has_installment_product_context(customer_context)
            and _requested_iphone_model_keys(assistant_context) == selected_models
        ):
            # A bare model number can match the selection parser while
            # leaving the installment lookup without a product name.
            number, variant = selected_models[0]
            model = f"iPhone {number} {variant}".strip()
            # A photo caption or a single matching offer can identify the
            # unit when the customer only specified its model and capacity.
            if (
                not _requested_catalog_colors(customer_context, [])
                and _requested_battery_health(customer_context) is None
                and not selected_one_condition
            ):
                photographed = _recent_photographed_product(
                    [{"role": "assistant", "content": assistant_context}]
                )
                offers = [
                    query
                    for _, query, label in _quoted_iphone_options(
                        assistant_context, require_capacity=False
                    )
                    if _requested_iphone_model_keys(label) == selected_models
                    and (not selected_capacity_keys or
                         _requested_capacity_keys(label) == selected_capacity_keys)
                ]
                if photographed:
                    model = photographed
                elif len(offers) == 1:
                    model = offers[0]
            customer_context = f"{model}\n{customer_context}"
        selection_capacity_hint = current_capacity_hint
        if not selection_capacity_hint and len(selected_capacity_keys) == 1:
            selection_capacity_hint = f"capacidade solicitada: {selected_capacity_keys[0]}"
        elif not selection_capacity_hint and len(assistant_capacity_keys) == 1:
            selection_capacity_hint = f"capacidade solicitada: {assistant_capacity_keys[0]}"
        return include_current_condition(
            "\n".join(
                part
                for part in (
                    selection_capacity_hint,
                    customer_context,
                    history_condition,
                    current,
                )
                if part
            ).strip()
        ).strip()

    for item in reversed(history or []):
        assistant_context = item.get("content", "")
        # Word boundaries keep "antecipado" from matching the substring "ipad".
        if item.get("role") == "assistant" and re.search(
            r"\b(?:iphone|ipad|macbook|airpods?|apple\s+watch|produto)\w*\b",
            _normalize(assistant_context),
        ):
            assistant_context = _strip_unavailable_catalog_claims(assistant_context)
            if strip_assistant_constraints:
                assistant_context = _strip_catalog_history_constraints(assistant_context)
            # Keep a unique capacity from the selected offer/table ahead of catalog ranking.
            assistant_capacity_keys = _requested_capacity_keys(assistant_context)
            assistant_capacity_hint = (
                f"capacidade solicitada: {assistant_capacity_keys[0]}"
                if not current_capacity_hint and len(assistant_capacity_keys) == 1
                else ""
            )
            return include_current_condition(
                "\n".join(
                    part
                    for part in (
                        current_capacity_hint or assistant_capacity_hint,
                        assistant_context,
                        current,
                    )
                    if part
                ).strip()
            ).strip()
    previous_user_text = [
        item.get("content", "").strip()
        for item in (history or [])
        if item.get("role") == "user" and item.get("content", "").strip()
    ]
    return include_current_condition(
        "\n".join(
            part for part in (current_capacity_hint, *previous_user_text[-4:], current) if part
        ).strip()
    ).strip()

def _recent_priced_catalog_options(
    text: str,
    history: list[dict[str, str]] | None,
) -> tuple[str, ...]:
    """Recover priced iPhones for plural questions or a follow-up to a two-model quote."""
    normalized = _normalize(text)
    if not _requested_installments(text) or _has_product_reference(normalized):
        return ()
    plain_question = re.fullmatch(
        r"(?:e )?(?:qual (?:o )?)?valor (?:da|das) parcelas? em \d{1,2}\s*x[?!.]*",
        normalized,
    )
    if not plain_question and not re.search(
        r"\b(?:deles|delas|de todos|de todas|os dois|as duas|ambos|ambas|cada um|cada uma)\b",
        normalized,
    ):
        return ()

    recent = (history or [])[-8:]
    for index in reversed(range(len(recent))):
        entry = recent[index]
        content = entry.get("content", "")
        if entry.get("role") == "user" and _has_product_reference(_normalize(content)):
            break
        if entry.get("role") != "assistant":
            continue
        options = []
        for line in content.splitlines():
            if not re.match(r"^\s*[•*-]\s*iphone\b", line, flags=re.IGNORECASE):
                continue
            fields = re.split(r"\s+—\s+", line.strip().lstrip("•*- ").strip())
            if len(fields) < 5 or not re.match(r"^R\s*\$", fields[4]):
                continue
            name, color, capacity, condition, price_and_battery = fields[:5]
            if len(_requested_iphone_model_keys(name)) != 1:
                continue
            battery = _requested_battery_health(price_and_battery)
            details = [name, capacity, condition, color]
            if battery is not None:
                details.append(f"bateria {battery:g}%")
            details.append(price_and_battery.split("|", 1)[0].strip())
            options.append(" ".join(details))
        if options:
            if plain_question:
                request = next(
                    (
                        turn["content"]
                        for turn in reversed(recent[:index])
                        if turn.get("role") == "user"
                        and _has_product_reference(_normalize(turn.get("content", "")))
                    ),
                    "",
                )
                models = _requested_iphone_model_keys(request)
                offered = {key for option in options for key in _requested_iphone_model_keys(option)}
                if len(models) != 2 or len(offered) != len(options) or not offered.issubset(models):
                    return ()
            return tuple(dict.fromkeys(options))
        if _has_product_reference(_normalize(content)):
            break
    return ()


def _multi_model_installment_queries(
    text: str,
    history: list[dict[str, str]] | None,
) -> tuple[str, ...]:
    """Split a multi-model installment request while keeping each model's details."""
    normalized = _canonicalize_reversed_iphone_models(_normalize(text))
    normalized = _normalize_iphone_list_separators(normalized)
    requested_models = _requested_iphone_model_keys(normalized)
    if len(requested_models) <= 1:
        return ()

    mentions = []
    for match in _MODEL_PATTERN.finditer(normalized):
        raw_number = match.group("number") or match.group("legacy")
        if not raw_number:
            continue
        number: int | str = int(raw_number) if raw_number.isdigit() else raw_number.upper()
        variant = " ".join((match.group("variant") or "").split()).lower()
        mentions.append(((number, variant), match.start(), match.end()))
    if tuple(model for model, _start, _end in mentions) != requested_models:
        return ()

    separator_pattern = re.compile(r"\b(?:e|ou|or|and)\b|[,/;]")
    queries: list[str] = []
    segment_start = 0
    for index, (_model, _start, end) in enumerate(mentions[:-1]):
        next_start = mentions[index + 1][1]
        separators = list(separator_pattern.finditer(normalized, end, next_start))
        if not separators:
            return ()
        separator = separators[-1]
        boundary_start = separator.start()
        boundary_end = separator.end()
        segment = normalized[segment_start:boundary_start].strip()
        if _requested_iphone_model_keys(segment) != (requested_models[index],):
            return ()
        queries.append(segment)
        segment_start = boundary_end

    final_segment = normalized[segment_start:].strip()
    if _requested_iphone_model_keys(final_segment) != (requested_models[-1],):
        return ()
    queries.append(final_segment)

    history_condition = _history_installment_condition(text, history)
    if history_condition:
        queries = [f"{query}\n{history_condition}" for query in queries]
    return tuple(queries)


"""Product identification and availability filters."""

from __future__ import annotations

import re
from typing import Any

from app.adapters.catalog_cache import (
    _COMMON_CATALOG_COLOR_NAMES,
    _catalog_families,
    _closed_iphone_model_range,
    _requested_iphone_model_keys,
)
from app.agent_rules.text import _normalize
from app.trade_in import is_trade_in_request


def _is_iphone_17_catalog_list_request(text: str) -> bool:
    normalized = _normalize(text or "")
    return bool(
        re.search(r"\b17\b", normalized)
        and re.search(r"\bpro\s+max\b", normalized)
        and re.search(r"\b(?:disponivel|disponibilidade|estoque)\b", normalized)
        and re.search(r"\b(?:compr\w*|quer\w*)\b", normalized)
    )


def _unanswered_iphone_17_catalog_request(
    history: list[dict[str, str]] | None,
) -> str | None:
    entries = (history or [])[-8:]
    candidate_index = next(
        (
            index
            for index in range(len(entries) - 1, -1, -1)
            if entries[index].get("role") == "user"
            and _is_iphone_17_catalog_list_request(entries[index].get("content", ""))
        ),
        None,
    )
    if candidate_index is None:
        return None

    for entry in entries[candidate_index + 1 :]:
        if entry.get("role") != "assistant":
            continue
        answer = _normalize(entry.get("content", ""))
        if re.search(r"\biphone\s+17\b", answer) and re.search(
            r"\b(?:disponivel|disponibilidade|opcoes?|estoque|lacrado)\b|\br\$",
            answer,
        ):
            return None
    return entries[candidate_index].get("content") or None


def _is_broad_iphone_17_catalog_request(text: str) -> bool:
    normalized = _normalize(text or "")
    has_line_request = bool(
        re.search(
            r"\b(?:para\s+cada|linha\s+(?:completa|17)|todos?\s+(?:os\s+)?modelos)\b",
            normalized,
        )
        or re.search(r"\bquais\s+modelos\s+(?:de\s+)?(?:iphone\s*)?17\b", normalized)
    )
    has_specific_filter = bool(
        _requested_capacity_keys(text)
        or _requested_catalog_colors(text, [])
        or re.search(r"\b(?:lacrad\w*|seminov\w*|usad\w*|novo|nova)\b", normalized)
    )
    return has_line_request and not has_specific_filter


def _has_iphone_17_pro_comparison_request(text: str) -> bool:
    normalized = _normalize(text or "")
    return bool(
        re.search(
            r"\bpro\b.{0,35}\bpro\s+max\b|\bpro\s+max\b.{0,35}\bpro\b",
            normalized,
        )
    )


def _combined_iphone_17_catalog_request(
    text: str,
    history: list[dict[str, str]] | None = None,
) -> str | None:
    """Recover the catalog part when an iPhone 17 request and buyback are combined."""
    import app.agent as rules

    buyback_match = rules._IMPLICIT_DEVICE_BUYBACK_PRICE_RE.search(text or "")
    if not buyback_match:
        return None

    catalog_request = (text or "")[: buyback_match.start()]
    buyback_request = (text or "")[buyback_match.start() :]
    if not is_trade_in_request(buyback_request):
        return None
    if _is_iphone_17_catalog_list_request(catalog_request):
        return catalog_request
    return _unanswered_iphone_17_catalog_request(history)


def _without_installment_count_list(normalized: str) -> str:
    if not re.search(
        r"\b(?:simul\w*|sublim\w*|calcul\w*|parcel\w*|"
        r"(?:1[0-8]|[1-9])\s*(?:x|vezes))\b",
        normalized,
    ):
        return normalized

    count = r"(?:1[0-8]|[1-9])"
    separator = r"(?:\s*[,/]\s*|\s+(?:e|ou)\s+)"
    count_list = re.compile(
        rf"\b{count}(?:\s*x)?(?:{separator}(?:em\s+)?{count}(?:\s*x)?)*"
        rf"{separator}(?:em\s+)?{count}\s*(?:x|vezes|parcelas?)\b"
    )
    match = count_list.search(normalized)
    while match:
        prefix = normalized[: match.start()]
        if not re.search(
            r"\b(?:iphones?|ipads?|macbooks?|airpods?|apple\s+watch)\s*$",
            prefix,
        ):
            return normalized[: match.start()] + " " + normalized[match.end() :]

        model_number = re.match(r"\d{1,2}", match.group())
        if model_number is None:
            return normalized
        match = count_list.search(normalized, match.start() + model_number.end())
    return normalized


def _has_product_reference(normalized: str) -> bool:
    # A bare number is not enough to identify a product: values such as
    # "1k" (entry) and "18x" (installments) are common in the same chat.
    # Accept a validated model range, variant or explicit catalog condition,
    # such as "do 13 ao 16", "16 pro" or "16 lacrado".
    model_reference_text = _without_installment_count_list(normalized)
    return bool(
        _catalog_families(normalized)
        or _closed_iphone_model_range(normalized) is not None
        or re.search(r"\b\d{1,2}\s+(?:e|pro|max|air|mini|plus)\b", model_reference_text)
        or re.search(
            r"\b\d{1,2}\s+(?:novo|nova|lacrado|lacrados|encomenda|"
            r"seminovo|seminovos|usado|usados)\b",
            normalized,
        )
    )


_SEMINOVO_TRADE_IN_CATALOG_TARGET_RE = re.compile(
    r"\b(?:procur(?:ando|ava|ar|o|a)|busc(?:ando|ava|ar|o|a)|"
    r"quer(?:endo|ia|o|er)|gostaria\s+de)\b.{0,48}?"
    r"\b(?:semi(?:[\s-]*nov[oa]s?)?|usad[oa]s?)\b\s+"
    r"(?P<models>\d{1,2}(?:\s*(?:pro\s*max|pro|max|plus|mini|air|e|se))?"
    r"(?:\s*/\s*\d{1,2}(?:\s*(?:pro\s*max|pro|max|plus|mini|air|e|se))?)?)"
    r"(?=\s*(?:para|pra|na)\s+troca\b|\s*(?:[,.;!?]|$))",
    re.IGNORECASE,
)


def _is_explicit_catalog_price_request(text: str) -> bool:
    normalized = _normalize(text)
    return bool(
        normalized
        and _has_product_reference(normalized)
        and re.search(
            r"\b(?:precos?|valor(?:es)?|custa|cotacao)\b|\bquanto\s+(?:custa|fica)\b",
            normalized,
        )
    )


def _is_independent_payment_methods_request(text: str) -> bool:
    normalized = _normalize(text)
    if not normalized:
        return False
    if re.search(r"\b(?:forma[s]?|metodo[s]?|meio[s]?|condicoes)\s+de\s+pagamento\b", normalized):
        return True
    asks_about_payment_methods = re.search(
        r"\b(?:aceita(?:m)?|posso\s+pagar|pagar\s+com)\b",
        normalized,
    )
    names_payment_method = re.search(
        r"\b(?:pix|dinheiro|debito|credito|cartao|cartoes)\b",
        normalized,
    )
    return bool(asks_about_payment_methods and names_payment_method)


def _is_product_availability_request(
    text: str,
    history: list[dict[str, str]] | None = None,
    *,
    allow_buyer_interest_with_image: bool = False,
    buyer_interest_text: str | None = None,
) -> bool:
    """Route a product-specific availability question without an LLM guess."""
    import app.agent as rules

    normalized = _normalize(text)
    accessory_request = rules._is_accessory_catalog_request(normalized)
    bare_model_request = rules._is_bare_model_availability_request(text)
    catalog_followup = (
        rules._is_bare_model_catalog_followup(text, history)
        or rules._pending_iphone_variant_catalog_context(text, history) is not None
        or (
            rules._is_catalog_price_followup(text) and rules._has_recent_catalog_product_context(history)
        )
    )
    contextual_ready_stock_followup = rules._is_contextual_pronta_entrega_followup(text, history)
    ipad_model_alternative_price_followup = rules._is_ipad_model_alternative_price_followup(
        text,
        history,
    )
    installment_budget_request = rules._is_installment_budget_options_request(text, history)
    generic_phone_budget_request = bool(
        re.search(r"\bcelulares?\b", normalized) and rules._extract_budget_limit(text) is not None
    )
    if not normalized or (
        not _has_product_reference(normalized)
        and not generic_phone_budget_request
        and not installment_budget_request
        and not accessory_request
        and not bare_model_request
        and not catalog_followup
        and not contextual_ready_stock_followup
    ):
        return False
    if (
        rules._is_available_list_request(text) or rules._is_sealed_catalog_list_request(text)
    ) and not installment_budget_request:
        return False
    if (
        allow_buyer_interest_with_image
        and rules._is_catalog_buyer_interest(buyer_interest_text)
        and _has_product_reference(normalized)
    ):
        return True
    explicit_catalog_price_request = _is_explicit_catalog_price_request(text)
    explicit_availability_question = bool(
        _has_product_reference(normalized)
        and re.search(r"\b(?:qual|quais)\s+(?:esta|estao)\s+disponivel\b", normalized)
    )
    has_specialized_detail = any(
        marker in normalized
        for marker in (
            "foto",
            "imagem",
            "parcel",
            "entrada",
            "sinal",
            "garantia",
            "reserva",
            "endereco",
            "horario",
            "nota fiscal",
            "quantas vezes",
            "em quantas",
        )
    )
    if (
        has_specialized_detail and not explicit_availability_question and not installment_budget_request
    ) or ("entrega" in normalized and not rules._has_pronta_entrega_reference(text)):
        return False
    if "pagamento" in normalized and not explicit_catalog_price_request:
        return False
    if ipad_model_alternative_price_followup:
        return True
    if installment_budget_request:
        return True
    if catalog_followup or contextual_ready_stock_followup:
        return True
    if accessory_request or _closed_iphone_model_range(normalized) is not None:
        return True
    if rules._is_cheapest_catalog_request(normalized):
        return True
    availability_phrases = (
        "tem",
        "teria",
        "disponivel",
        "disponibilidade",
        "em estoque",
        "estoque",
        "a venda",
        "vende",
        "possui",
        "quanto custa",
        "quanto esta",
        "quanto fica",
        "qual o preco",
        "valor",
        "valores",
        "preco",
        "precos",
        "cotar",
        "cotacao",
        "novo",
        "nova",
        "novos",
        "novas",
        "lacrado",
        "lacrados",
        "encomenda",
        "semi",
        "seminovo",
        "seminovos",
        "usado",
        "usados",
    )
    if any(re.search(rf"\b{re.escape(phrase)}\b", normalized) for phrase in availability_phrases):
        return True
    if re.match(r"^(?:iphones?|ipads?|mac(?:books?)?|airpods?|apple\s+watch)\b", normalized):
        return True
    has_purchase_intent = any(
        phrase in normalized
        for phrase in (
            "gostaria de ver",
            "gostaria de saber mais",
            "gostaria de informacoes sobre",
            "queria ver",
            "quero ver",
            "quero comprar",
            "possibilidade de comprar",
            "procuro",
            "procurando",
            "preciso",
            "necessito",
        )
    )
    has_purchase_interest = bool(
        re.search(
            r"\b(?:(?:me\s+)?interessei\s+(?:no|na|em)|"
            r"tenho\s+(?:o\s+)?interesse\s+(?:no|na|em))\b",
            normalized,
        )
        and not re.search(
            r"\bnao\s+(?:me\s+interessei|tenho\s+(?:o\s+)?interesse)\b",
            normalized,
        )
        or rules._is_catalog_buyer_interest(normalized)
    )
    has_catalog_model_correction = bool(
        re.search(r"\b(?:na\s+verdade\s+)?(?:eu\s+)?queria\s+(?:o|a|um|uma)\b", normalized)
        and rules._has_recent_catalog_product_context(history)
    )
    has_broad_filter = rules._extract_budget_limit(text) is not None or any(
        marker in normalized
        for marker in ("faixa de", "orcamento", "em torno de", "cerca de", "por volta de")
    )
    return bool(
        (
            has_purchase_intent
            or has_purchase_interest
            or has_catalog_model_correction
            or has_broad_filter
        )
        and (
            _catalog_families(normalized)
            or _has_product_reference(normalized)
            or generic_phone_budget_request
        )
    )


def _is_unresolved_iphone_model_selection(text: str) -> bool:
    import app.agent as rules

    normalized = _normalize(text)
    has_model_selection_prompt = bool(
        re.search(r"\bmodelo\s+em\s+mente\b", normalized)
        and re.search(r"\b(?:compr\w*|lacrad\w*)\b", normalized)
    )
    buyer_purchase_interest = bool(
        re.search(
            r"\b(?:tenho|teria|teriam)\s+interesse\s+em\s+compr\w*\b",
            normalized,
        )
    )
    first_iphone_purchase = bool(
        rules._is_affirmative_first_iphone_statement(normalized)
        and re.search(
            r"\b(?:pretend\w*|planej\w*|vou|quero)\b.{0,30}\bcompr\w*\b",
            normalized,
        )
    )
    return bool(
        "iphone" in _catalog_families(normalized)
        and not _requested_iphone_model_keys(normalized)
        and rules._extract_budget_limit(text) is None
        and (has_model_selection_prompt or first_iphone_purchase or buyer_purchase_interest)
    )


def _is_case_accessory_request(text: str) -> bool:
    normalized = _normalize(text)
    if not re.search(
        r"\b(?:capinha|capa|case|pelicula|protetor(?:\s+de\s+camera)?)\b",
        normalized,
    ):
        return False
    if normalized.strip(" ?!.,") in {"capinha", "capa", "case", "pelicula", "protetor de camera"}:
        return True
    return bool(
        re.search(
            r"\b(?:quanto|valor|preco|custa|a partir|tem|vende|disponivel|consegue|conseguem)\b",
            normalized,
        )
    )


def _requested_capacity_keys(text: str) -> tuple[str, ...]:
    normalized = _normalize(text)
    keys: list[str] = []
    for match in re.finditer(r"\b(\d+(?:[.,]\d+)?)\s*(gb|tb|g|t)\b", normalized):
        number = match.group(1).replace(",", ".")
        unit = "tb" if match.group(2) in {"tb", "t"} else "gb"
        # Apple Watch catalog rows use 4G for cellular connectivity. It is
        # not a customer request for 4 GB of storage.
        if (
            unit == "gb"
            and match.group(2) == "g"
            and number == "4"
            and re.search(r"\bapple\s+watch\b", normalized)
        ):
            continue
        # In Portuguese, "tb" commonly means "também". When it follows
        # "iPhone" directly, a current model such as "iPhone 17 tb?" must
        # not be interpreted as a 17 TB capacity filter.
        if unit == "tb" and re.search(r"\biphones?\s*$", normalized[: match.start()]):
            continue
        if number.endswith(".0"):
            number = number[:-2]
        # Accept the common customer shorthand for the iPhone 512 GB option.
        if unit == "gb" and number == "500":
            number = "512"
        key = f"{number}{unit}"
        if key not in keys:
            keys.append(key)
    for match in re.finditer(r"\b(1024|512|256|128|64|32)\b", normalized):
        key = f"{match.group(1)}gb"
        if key not in keys:
            keys.append(key)
    return tuple(keys)


_RequestedModelKey = tuple[int | str, str]
_RequestedModelScope = tuple[str, tuple[str, ...], tuple[str, ...]]


def _requested_model_segments(text: str) -> dict[_RequestedModelKey, tuple[str, ...]]:
    """Split batched customer lines into the iPhone model each line refers to."""
    import app.agent as rules

    segments_by_model: dict[_RequestedModelKey, list[str]] = {}
    for line in text.splitlines():
        line = line.strip()
        models = _requested_iphone_model_keys(line)
        if len(models) == 1:
            model_segments = ((models[0], line),)
        elif len(models) > 1:
            segments = rules._multi_model_installment_queries(line, None)
            model_segments = tuple(zip(models, segments)) if len(segments) == len(models) else ()
        else:
            model_segments = ()
        for model, segment in model_segments:
            segments_by_model.setdefault(model, []).append(segment)
    return {model: tuple(segments) for model, segments in segments_by_model.items()}


def _requested_catalog_colors(text: str, items: list[Any]) -> tuple[str, ...]:
    """Find color names in a customer request, even when none are in stock."""
    import app.agent as rules

    normalized = re.sub(r"\s*[-‐‑–—]\s*", " ", _normalize(text))
    if not normalized:
        return ()

    known_colors = {
        *_COMMON_CATALOG_COLOR_NAMES,
        *rules._catalog_color_map(items).keys(),
    }
    matches: list[tuple[int, int, str]] = []
    for color in known_colors:
        normalized_color = re.sub(r"\s*[-‐‑–—]\s*", " ", _normalize(color)).strip()
        if not normalized_color:
            continue
        match = re.search(
            rf"(?<!\w){re.escape(normalized_color)}(?!\w)",
            normalized,
        )
        if match:
            matches.append((match.start(), match.end(), normalized_color))

    selected: list[tuple[int, int, str]] = []
    for candidate in sorted(matches, key=lambda item: (item[0], -(item[1] - item[0]))):
        start, end, _color = candidate
        if any(
            start < selected_end and selected_start < end for selected_start, selected_end, _ in selected
        ):
            continue
        selected.append(candidate)

    negated_color_spans: set[tuple[int, int]] = set()
    for negation in re.finditer(r"\b(?:nao|sem|exceto)\b", normalized):
        scope_start = negation.end()
        remainder = normalized[scope_start:]
        if negation.group() == "sem" and re.match(r"\s+duvida\b", remainder):
            continue
        if negation.group() == "nao" and re.match(r"\s+apenas\b", remainder):
            continue
        clause_break = re.search(
            r"[,;.!?]|\b(?:mas|porem|e\s+sim|so\s+que)\b",
            remainder,
        )
        scope_end = scope_start + clause_break.start() if clause_break else len(normalized)
        scoped_colors = [
            (start, end) for start, end, _color in selected if scope_start <= start < scope_end
        ]
        if negation.group() == "nao" and scoped_colors:
            first_color_start = min(start for start, _end in scoped_colors)
            prefix = normalized[scope_start:first_color_start].strip()
            preference_phrase = bool(
                re.search(
                    r"\b(?:quero|queria|gosto|gostaria|prefiro|prefira|aceito|"
                    r"aceitaria|desejo|escolho|escolheria)\b",
                    prefix,
                )
            )
            availability_phrase = bool(
                re.search(
                    r"\b(?:tem|teria|tenho|tinha|esta|estar|disponivel|existe|"
                    r"encontrei|aparece|vende|vendido)\b",
                    prefix,
                )
            )
            simple_prefix_words = {
                "o",
                "a",
                "cor",
                "na",
                "no",
                "de",
                "do",
                "da",
                "em",
                "um",
                "uma",
                "esse",
                "essa",
                "este",
                "e",
                "ser",
                "seria",
            }
            simple_prefix = all(word in simple_prefix_words for word in prefix.split())
            if availability_phrase or not (preference_phrase or simple_prefix):
                continue
        if negation.group() == "nao" and not scoped_colors and clause_break:
            previous_colors = [
                (start, end) for start, end, _color in selected if end <= negation.start()
            ]
            next_clause_start = scope_start + clause_break.end()
            has_following_color = any(start >= next_clause_start for start, end, _color in selected)
            if previous_colors and has_following_color:
                previous_color = max(previous_colors, key=lambda span: span[1])
                if re.fullmatch(
                    r"[\s,;.!?]*",
                    normalized[previous_color[1] : negation.start()],
                ):
                    negated_color_spans.add(previous_color)
        negated_color_spans.update(scoped_colors)

    return tuple(color for start, end, color in selected if (start, end) not in negated_color_spans)


def _has_sealed_reference(normalized: str) -> bool:
    return (
        _has_new_condition_reference(normalized)
        or "encomenda" in normalized
        or _is_seminovo_exclusion(normalized)
    )


def _is_seminovo_exclusion(normalized: str) -> bool:
    seminovo_term = r"(?:seminov[oa]s?|semi[\s-]+nov[oa]s?|usad[oa]s?)"
    return bool(
        re.search(
            rf"\b(?:sem\s+(?:ser\s+)?|nao\s+(?:(?:quero|aceito|procuro|busco|sendo|ser)\s+)?)"
            rf"{seminovo_term}\b",
            normalized,
        )
    )


def _has_new_condition_reference(normalized: str) -> bool:
    without_semi_novo = re.sub(r"\bsemi[\s-]+nov[oa]s?\b", " ", normalized)
    return bool(re.search(r"\b(?:lacrad\w*|nov[oa]s?)\b", without_semi_novo))


def _has_seminovo_reference(normalized: str) -> bool:
    if _is_seminovo_exclusion(normalized):
        return False
    return any(
        marker in normalized
        for marker in ("seminovo", "seminovos", "semi novo", "semi novos", "usado", "usados")
    ) or bool(re.search(r"\bsemis?\b", normalized))


def _has_explicit_sealed_condition(normalized: str) -> bool:
    """Recognize a direct sealed condition, excluding fulfillment wording."""
    return _has_new_condition_reference(normalized) or _is_seminovo_exclusion(normalized)


def _is_neutral_encomenda_availability(normalized: str) -> bool:
    """Keep "para encomenda" from hiding an explicitly available used device."""
    return bool(re.search(r"\bencomendas?\b", normalized)) and not (
        _has_explicit_sealed_condition(normalized) or _has_seminovo_reference(normalized)
    )


def _availability_catalog_query(query: str) -> str:
    normalized = _normalize(query)
    if _is_neutral_encomenda_availability(normalized):
        query = re.sub(r"\bencomendas?\b", " ", query, flags=re.IGNORECASE)
    # A quoted price is a selector for the catalog, not a product identifier.
    # Keep its numeric digits out of token search so they cannot match unrelated
    # SKU/product IDs and crowd the intended model out of the candidate set.
    query = re.sub(
        r"\br\$\s*\d+(?:\.\d{3})*(?:,\d{2})?\b",
        " ",
        query,
        flags=re.IGNORECASE,
    )
    # Mercado Phone stores the product type as singular "Celular". Keep a
    # generic plural request searchable before the later budget filter runs.
    return re.sub(r"\bcelulares\b", "celular", query, flags=re.IGNORECASE)

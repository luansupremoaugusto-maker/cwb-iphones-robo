"""Resolve product references across messages and offers."""

from __future__ import annotations

import re

from app.adapters.catalog_cache import (
    _catalog_families,
    _requested_battery_health,
    _requested_iphone_model_keys,
)
from app.agent_rules.text import _normalize
from app.trade_in import (
    is_photo_offer_confirmation,
    is_trade_in_context_request,
    is_trade_in_request,
    trade_in_catalog_target,
)


def _product_context_query(
    text: str,
    history: list[dict[str, str]] | None,
    *,
    strip_assistant_constraints: bool = False,
) -> str:
    """Preserva a referência do produto atual ao consultar o histórico."""
    import app.agent as rules

    current = text.strip()
    normalized = _normalize(current)
    selected_row_context = rules._selected_catalog_row_context(current, history)
    if selected_row_context:
        return selected_row_context
    price_selector_context = rules._photo_price_selector_context(current, history)
    if price_selector_context:
        return price_selector_context
    pending_variant_context = _pending_iphone_variant_price_context(current, history)
    if pending_variant_context:
        return pending_variant_context
    if rules._has_product_reference(normalized):
        return current

    def is_specific_product_answer(content: str) -> bool:
        answer = _normalize(content)
        return bool(
            rules._has_product_reference(answer)
            and any(
                marker in answer
                for marker in ("r$", "bateria", "disponivel", "disponibilidade", "capacidade", "gb")
            )
            and not any(
                marker in answer for marker in ("lista completa", "novos lacrados por encomenda")
            )
        )

    entries: list[tuple[int, str | None, str]] = []
    for index, item in enumerate(history or []):
        content = item.get("content", "").strip()
        if not content:
            continue
        role = item.get("role")
        if role == "user" and is_trade_in_context_request(
            content,
            (history or [])[:index],
        ):
            # The customer's trade-in phone is not the catalog product they
            # are considering. Keep an explicit upgrade target when present.
            content = trade_in_catalog_target(content) or ""
            if not content:
                continue
        entries.append((index, role, content))
    alternative_models_context = rules._photo_alternative_models_context(text, entries)
    if alternative_models_context:
        return f"{alternative_models_context}\n{current}".strip()

    anchors = [
        index
        for index, role, content in entries
        if role == "user"
        and (
            rules._has_product_reference(_normalize(content))
            or rules._extract_bare_catalog_model_reference(content)
        )
    ]
    anchor_index = anchors[-1] if anchors else 0

    image_anchor = any(
        index == anchor_index and role == "user" and rules._is_image_history_entry(content)
        for index, role, content in entries
    )

    parts: list[str] = []
    product_answer_index: int | None = None
    # A confirmed unit offer may be more precise than the original screenshot.
    if image_anchor and history and len(history) >= 3 and is_photo_offer_confirmation(current, history):
        offer = history[-1].get("content", "")
        selection = rules._CATALOG_BATTERY_UNIT_SELECTION_RE.fullmatch(
            _normalize(history[-2].get("content", ""))
        )
        if (
            selection
            and history[-2].get("role") == "user"
            and history[-1].get("role") == "assistant"
            and len(_requested_iphone_model_keys(offer)) == 1
            and len(rules._requested_capacity_keys(offer)) == 1
            and _requested_battery_health(offer) == float(selection["health"].replace(",", "."))
            and len(re.findall(r"\d+\s*%", offer)) == 1
        ):
            return f"{offer}\n{current}"
    if not image_anchor:
        for index, role, content in reversed(entries):
            if index >= anchor_index and role == "assistant" and is_specific_product_answer(content):
                context_content = re.sub(
                    r"\b(?:pelicula|capa|capinha|case|fonte|cabo|carregador|protetor|suporte)s?\b",
                    " ",
                    content,
                ).strip()
                context_content = _strip_unavailable_catalog_claims(context_content)
                context_content = "\n".join(
                    re.sub(r"\s+", " ", line).strip()
                    for line in context_content.splitlines()
                    if line.strip()
                )
                if strip_assistant_constraints:
                    context_content = rules._strip_catalog_history_constraints(context_content)
                if context_content and context_content not in parts:
                    parts.append(context_content)
                    product_answer_index = index
                break
    if product_answer_index is not None:
        anchor_content = next(
            (content for index, role, content in entries if index == anchor_index and role == "user"),
            "",
        )
        anchor_models = _requested_iphone_model_keys(anchor_content)
        preserve_anchor = bool(
            anchor_content
            and rules._has_product_reference(_normalize(anchor_content))
            and len(anchor_models) <= 1
        )
        pre_answer_user_start = anchor_index if preserve_anchor else anchor_index + 1
        parts.extend(
            content
            for index, role, content in entries
            if pre_answer_user_start <= index < product_answer_index
            and role == "user"
            and content not in parts
        )
    user_context_start = product_answer_index + 1 if product_answer_index is not None else anchor_index
    for index, role, content in entries:
        if index >= user_context_start and role == "user" and content not in parts:
            parts.append(content)
    parts.append(current)
    return "\n".join(parts[-6:]).strip()


def _pending_iphone_variant_price_context(
    text: str,
    history: list[dict[str, str]] | None,
) -> str | None:
    """Resolve a variant named in a short customer follow-up before a price question."""
    import app.agent as rules

    if not history or not rules._is_catalog_price_followup(text):
        return None

    entries = [
        (index, entry.get("role"), entry.get("content", "").strip())
        for index, entry in enumerate(history)
        if entry.get("content", "").strip()
    ]
    latest_assistant_index = max(
        (index for index, role, _content in entries if role == "assistant"),
        default=-1,
    )
    pending_users = [
        content for index, role, content in entries if role == "user" and index > latest_assistant_index
    ]
    if len(pending_users) < 2:
        return None

    variant_message = _normalize(pending_users[-1])
    if not re.fullmatch(r"(?:(?:e|ou)\s+)?(?:(?:o|a)\s+)?pro\s+max[?!.,]*", variant_message):
        return None

    base_request = pending_users[-2]
    models = _requested_iphone_model_keys(base_request)
    if (
        len(models) != 1
        or models[0][1]
        or not isinstance(models[0][0], int)
        or not rules._is_product_availability_request(base_request)
        or is_trade_in_request(base_request)
    ):
        return None

    generation = models[0][0]
    residual_request = re.sub(
        rf"\b(?:iphone\s*)?{generation}\b",
        " ",
        base_request,
        flags=re.IGNORECASE,
    )
    residual_request = re.sub(r"[\s?!.,;]+$", "", residual_request).strip()
    residual_request = re.sub(
        r"\b(?:o|a|um|uma)\s*$",
        "",
        residual_request,
        flags=re.IGNORECASE,
    ).strip()

    parts = [f"iPhone {generation} Pro Max"]
    if residual_request:
        parts.append(residual_request)
    parts.append(text.strip())
    return "\n".join(parts)


def _iphone_variant_selection(text: str, previous: str) -> str | None:
    """Change only the specified attributes of a recent iPhone offer."""
    import app.agent as rules

    normalized = _normalize(text).strip(" ?!.,")
    rows = "\n".join(
        line for line in previous.splitlines() if "R$" in line and _requested_iphone_model_keys(line)
    )
    if not rows:
        return None
    colors = rules._requested_catalog_colors(normalized, [])
    capacities = rules._requested_capacity_keys(normalized)
    if not (colors or capacities) or len(colors) > 1 or len(capacities) > 1:
        return None
    models = _requested_iphone_model_keys(previous)
    explicit = _requested_iphone_model_keys(text)
    if len(models) != 1 or (explicit and explicit != models):
        return None
    number, variant = models[0]
    model = f"iPhone {number} {variant}".strip()
    if variant == "e":
        model = f"iPhone {number}e"
    rest = normalized.replace(_normalize(model), " ")
    if colors:
        rest = rest.replace(colors[0], " ")
    if capacities:
        rest = re.sub(r"\b(?:\d+\s*(?:gb|tb|g|t)|1024|512|256|128|64|32)\b", " ", rest)
    if set(rest.split()) - {"e", "o", "a", "de", "na", "cor", "tem", "teria", "no", "em"}:
        return None

    colors = colors or rules._requested_catalog_colors(rows, [])
    capacities = capacities or rules._requested_capacity_keys(rows)
    return " ".join(
        filter(
            None,
            (
                "Tem",
                model,
                capacities[0] if len(capacities) == 1 else "",
                colors[0] if len(colors) == 1 else "",
                rules._product_interest_default_condition(rows),
            ),
        )
    )


def _pending_iphone_variant_catalog_context(
    text: str,
    history: list[dict[str, str]] | None,
) -> str | None:
    """Resolve a Pro Max mention against one recently offered base iPhone model."""
    import app.agent as rules

    normalized = _normalize(text)
    named_price_followup = bool(
        re.search(
            r"\biphone\s+pro\s+max\b.{0,30}\b(?:preco|valor|custa|quanto)\b",
            normalized,
        )
    )
    if (
        not normalized
        or not history
        or (
            rules._is_variant_catalog_list_request(text)
            and re.search(r"\b(?:listas?|opcoes|modelos|quais)\b", normalized)
        )
        or (rules._has_product_reference(normalized) and not named_price_followup)
        or _requested_iphone_model_keys(text)
        or rules._is_photo_request(text)
        or rules._is_accessory_catalog_request(text)
        or is_trade_in_request(text)
    ):
        return None

    has_variant_followup = named_price_followup or bool(
        re.fullmatch(
            r"(?:(?:e|ou|nem|tem|teria)\s+)*(?:o\s+)?pro\s+max[?!.,]*",
            normalized,
        )
        or re.search(
            r"(?:[?!.,;]\s*|\b(?:e|ou|nem)\s+)"
            r"(?:o\s+)?pro\s+max[?!.,]*(?:$|\s)",
            normalized,
        )
    )
    if not has_variant_followup or not rules._has_recent_catalog_product_context(history):
        return None

    latest_assistant_answer = next(
        (
            entry.get("content", "").strip()
            for entry in reversed(history)
            if entry.get("role") == "assistant" and entry.get("content", "").strip()
        ),
        "",
    )
    offered_models = _requested_iphone_model_keys(latest_assistant_answer)
    if len(offered_models) != 1 or not isinstance(offered_models[0][0], int) or offered_models[0][1]:
        return None

    generation = offered_models[0][0]
    condition = rules._product_interest_default_condition(latest_assistant_answer)
    model = f"iPhone {generation} Pro Max"
    if condition:
        model += f" {condition}"
    return f"{model}\n{text.strip()}"


def _catalog_price_unit_selection_query(
    text: str,
    history: list[dict[str, str]] | None,
) -> str | None:
    """Resolve a selected cash price against the offer that asked for a choice."""
    import app.agent as rules

    if rules._is_photo_request(text) or not history or history[-1].get("role") != "assistant":
        return None

    offer = _normalize(history[-1].get("content", ""))
    asks_which_unit = bool(
        re.search(
            r"\bqual\s+(?:delas|deles|das\s+duas|dos\s+dois|unidade|opcao)\b",
            offer,
        )
    )
    asks_to_simulate = bool(re.search(r"\b(?:simul\w*|parcel\w*)\b", offer))
    if not asks_which_unit or not asks_to_simulate:
        return None

    selection_history = [*history, {"role": "user", "content": text}]
    return rules._selected_installment_offer_context(selection_history)


def _battery_detail_context_query(text: str, history: list[dict[str, str]] | None) -> str | None:
    import app.agent as rules

    normalized = _normalize(text)
    health_reference = None
    if rules._is_battery_detail_request(text):
        health_match = re.search(
            r"\b(?:esse|essa|este|esta)\s+de\s+"
            r"(?P<health>\d{1,3}(?:[.,]\d+)?)\s*(?:%|por\s+cento)?\s+"
            r"(?:e|__copula__|tem|esta|possui)\s+(?:a\s+)?bateria\b",
            normalized,
        )
        if health_match:
            try:
                health_reference = float(health_match.group("health").replace(",", "."))
            except ValueError:
                return None
            if not 0 <= health_reference <= 100:
                return None

            if not history or history[-1].get("role") != "assistant":
                return None
            latest_offer = history[-1].get("content", "")
            models = _requested_iphone_model_keys(latest_offer)
            capacities = rules._requested_capacity_keys(latest_offer)
            has_seminovo = rules._has_seminovo_reference(latest_offer)
            has_sealed = rules._has_explicit_sealed_condition(latest_offer)
            if len(models) != 1 or len(capacities) != 1 or has_seminovo == has_sealed:
                return None

            offered_healths: list[float] = []
            for sentence in re.split(r"(?<=[.!?])\s+|\r?\n", latest_offer):
                normalized_sentence = _normalize(sentence)
                if not re.search(r"\bbateria\b", normalized_sentence):
                    continue
                for match in re.finditer(
                    r"\b(\d{1,3}(?:[.,]\d+)?)\s*(?:%|por\s+cento)(?!\w)",
                    normalized_sentence,
                ):
                    try:
                        offered_healths.append(float(match.group(1).replace(",", ".")))
                    except ValueError:
                        continue
            if round(health_reference, 2) not in {round(value, 2) for value in offered_healths}:
                return None

            (number, variant) = models[0]
            model_label = f"iPhone {number}"
            if variant:
                model_label += f" {variant}"
            condition = "seminovo" if has_seminovo else "lacrado"
            return f"{model_label} {capacities[0].upper()} {condition} bateria {health_reference:g}%"

    model_reference = rules._extract_bare_catalog_model_reference(text)
    if (
        re.search(r"\biphone\b", normalized)
        and not model_reference
        and not _requested_iphone_model_keys(text)
    ):
        return None
    has_explicit_family = bool(
        re.search(r"\b(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b", normalized)
    )
    if model_reference is None and not has_explicit_family:
        return None

    user_context = [
        entry.get("content", "").strip()
        for entry in (history or [])
        if entry.get("role") == "user" and entry.get("content", "").strip()
    ]
    parts = [*user_context[-4:], text.strip()]
    if model_reference:
        parts.append(model_reference)
    return "\n".join(part for part in parts if part).strip()


def _strip_unavailable_catalog_claims(value: str) -> str:
    """Keep unavailable alternatives from becoming targets after a positive listing."""
    import app.agent as rules

    pattern = re.compile(
        r"\b(?:n[aã]o\s+(?:temos?|encontr\w*|localiz\w*|h[aá]|"
        r"exist\w*|disponibiliz\w*)|indispon[ií]vel)\b"
        r"[^.!?\r\n]*(?:[.!?]|(?=\r?\n)|$)",
        flags=re.IGNORECASE,
    )

    def positive_offer_suffix(claim: str) -> str | None:
        def is_positive_offer(candidate: str) -> bool:
            normalized = _normalize(candidate)
            if not normalized or re.search(r"\b(?:nao|nem|indisponivel)\b", normalized):
                return False
            has_offer_detail = bool(
                re.search(
                    r"r\$|\b(?:bateria|bat|\d+\s*(?:gb|tb)|disponivel|"
                    r"disponibilidade|encontrei|temos|tenho)\b",
                    normalized,
                )
            )
            return rules._has_product_reference(normalized) and has_offer_detail

        for clause in claim.split(";"):
            contrast = re.search(
                r"\b(?:mas|por[eé]m|contudo|entretanto)\b",
                clause,
                re.IGNORECASE,
            )
            if contrast:
                suffix = clause[contrast.start() :]
                if is_positive_offer(clause[contrast.end() :]):
                    return suffix
            if is_positive_offer(clause):
                return clause
        return None

    def remove_if_following_listing(match: re.Match[str]) -> str:
        prefix = _normalize(value[: match.start()])
        has_positive_listing = rules._has_product_reference(prefix) and bool(
            re.search(
                r"r\$|\b(?:bateria|bat|\d+\s*(?:gb|tb)|disponivel|"
                r"disponibilidade|encontrei|temos|tenho)\b",
                prefix,
            )
        )
        if not has_positive_listing:
            return match.group(0)
        suffix = positive_offer_suffix(match.group(0))
        return f" {suffix}" if suffix else " "

    return pattern.sub(remove_if_following_listing, value)


def _customer_product_request_context_query(
    text: str,
    history: list[dict[str, str]] | None,
) -> str:
    """Keep customer requests within the current product conversation."""
    import app.agent as rules

    current = text.strip()
    pending_multi_model_context = rules._pending_multi_model_product_request_context(text, history)
    if pending_multi_model_context:
        return pending_multi_model_context

    user_entries = [
        (index, entry.get("content", "").strip())
        for index, entry in enumerate(history or [])
        if entry.get("role") == "user" and entry.get("content", "").strip()
    ]
    if not user_entries:
        return current

    current_families = set(_catalog_families(current))
    if not current_families:
        for _index, content in reversed(user_entries):
            if rules._has_product_reference(
                _normalize(content)
            ) or rules._extract_bare_catalog_model_reference(content):
                current_families = set(_catalog_families(content))
                if current_families:
                    break

    anchor_index: int | None = None
    current_iphone_models = set(_requested_iphone_model_keys(current))
    for index, content in reversed(user_entries):
        content_families = set(_catalog_families(content))
        if current_families and content_families and not current_families.intersection(content_families):
            break
        history_iphone_models = set(_requested_iphone_model_keys(content))
        if (
            current_iphone_models
            and history_iphone_models
            and current_iphone_models.isdisjoint(history_iphone_models)
        ):
            break
        if rules._has_product_reference(
            _normalize(content)
        ) or rules._extract_bare_catalog_model_reference(content):
            anchor_index = index
            break
    if anchor_index is None:
        return current

    relevant_user_messages = [
        content
        for index, content in user_entries
        if index >= anchor_index
        and (
            not current_families
            or not _catalog_families(content)
            or current_families.intersection(_catalog_families(content))
        )
    ]
    return "\n".join([*relevant_user_messages, current]).strip()

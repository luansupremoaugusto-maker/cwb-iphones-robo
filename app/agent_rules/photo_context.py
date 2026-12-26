"""Match photo follow-ups to recently discussed devices."""

from __future__ import annotations

import re

from app.adapters.catalog_cache import _catalog_families, _requested_iphone_model_keys
from app.agent_rules.text import _normalize


def _photo_alternative_models_context(
    text: str,
    entries: list[tuple[int, str | None, str]],
) -> str | None:
    """Use only the latest offered alternatives for a plural photo follow-up."""
    import app.agent as rules

    normalized = _normalize(text)
    if not rules._is_photo_request(text) or not re.search(r"\b(?:deles|delas)\b", normalized):
        return None

    latest_assistant = next(
        (content for _index, role, content in reversed(entries) if role == "assistant"),
        "",
    )
    alternative_marker = re.search(r"\balternativas?\b", latest_assistant, re.IGNORECASE)
    if alternative_marker is None:
        return None

    offer = latest_assistant[alternative_marker.end() :]
    first_model = re.search(r"\biphone\s+(?:\d{1,2}|xr)\b", offer, re.IGNORECASE)
    if first_model is None:
        return None

    offer = offer[first_model.start() :]
    candidates = re.split(
        r"\s+(?:ou|e)\s+(?=(?:(?:o|a)\s+)?iphone\s+(?:\d{1,2}|xr)\b)",
        offer,
        flags=re.IGNORECASE,
    )
    candidate_lines = [
        re.sub(r"^\s*(?:o|a)\s+(?=iphone\b)", "", candidate, flags=re.IGNORECASE).strip()
        for candidate in candidates
    ]
    model_keys = [
        models[0]
        for candidate in candidate_lines
        if len(models := _requested_iphone_model_keys(candidate)) == 1
    ]
    if len(candidate_lines) < 2 or len(set(model_keys)) < 2:
        return None
    return "\n".join(candidate_lines)


def _active_photo_price_request(
    text: str,
    history: list[dict[str, str]] | None,
) -> str:
    import app.agent as rules

    if rules._is_photo_request(text):
        return text
    if not _is_photo_context_followup(text, history):
        return ""
    return next(
        (
            entry.get("content", "").strip()
            for entry in reversed(history or [])
            if entry.get("role") == "user" and rules._is_photo_request(entry.get("content", ""))
        ),
        "",
    )


def _photo_price_selector_context(
    text: str,
    history: list[dict[str, str]] | None,
) -> str | None:
    """Recover only the prior offer rows selected by a customer's photo prices."""
    import app.agent as rules

    price_request = _active_photo_price_request(text, history)
    requested_prices = rules._photo_price_selectors(price_request)
    if not requested_prices:
        return None

    entries = [
        (index, entry.get("content", ""))
        for index, entry in enumerate(history or [])
        if entry.get("role") == "assistant"
    ]
    selected_lines: dict[int, set[int]] = {}
    line_cache: dict[int, list[str]] = {}
    for requested_price in requested_prices:
        selected_entry: int | None = None
        selected_indexes: set[int] = set()
        for index, content in reversed(entries):
            lines = content.splitlines()
            matching_indexes = {
                line_index
                for line_index, line in enumerate(lines)
                if requested_price in rules._photo_price_selectors(line)
            }
            if matching_indexes:
                selected_entry = index
                selected_indexes = matching_indexes
                line_cache[index] = lines
                break
        if selected_entry is None:
            return None
        selected_lines.setdefault(selected_entry, set()).update(selected_indexes)

    context_lines: list[str] = []
    requested_price_set = set(requested_prices)
    offer_price_pattern = re.compile(
        r"\br\s*\$\s*(?P<amount>\d{1,3}(?:[.,]\d{3})*(?:,\d{2})?|"
        r"\d{4,}(?:[.,]\d{2})?)",
        flags=re.IGNORECASE,
    )

    def keep_requested_price(match: re.Match[str]) -> str:
        amount = rules._parse_brl_amount(match.group("amount"))
        if amount is not None and round(amount * 100) in requested_price_set:
            return match.group(0)
        return ""

    for index in sorted(selected_lines):
        lines = line_cache[index]
        chosen_indexes = selected_lines[index]
        for line_index in sorted(chosen_indexes):
            line = lines[line_index].strip()
            line = offer_price_pattern.sub(keep_requested_price, line)
            line = re.sub(r"\s+", " ", line).strip()
            if not rules._has_product_reference(_normalize(line)):
                heading = next(
                    (
                        candidate.strip()
                        for candidate in reversed(lines[:line_index])
                        if rules._has_product_reference(_normalize(candidate))
                    ),
                    "",
                )
                if heading:
                    line = f"{heading}\n{line}"
            if line and line not in context_lines:
                context_lines.append(line)

    context_lines.extend([price_request, text])
    return "\n".join(dict.fromkeys(line for line in context_lines if line.strip()))


def _has_photo_request_in_history(
    history: list[dict[str, str]] | None,
    *,
    current_text: str | None = None,
) -> bool:
    """Return whether a photo request is still the active customer intent."""
    import app.agent as rules

    current_families = set(_catalog_families(current_text or ""))
    catalog_request = re.compile(
        r"\b(?:tem|teria|teriam|temos|valor|valores|preco|precos|precinhos?|"
        r"quanto|custa|disponivel|disponibilidade|estoque|possui|previsao)\b"
    )
    condition_only = {
        "lacrado",
        "lacrada",
        "novo",
        "nova",
        "seminovo",
        "seminova",
        "semi novo",
        "semi nova",
        "usado",
        "usada",
    }

    retrying_photos = rules._is_photo_retry_request(current_text or "")
    current_models = _requested_iphone_model_keys(current_text or "")
    for entry in reversed(history or []):
        role = entry.get("role")
        content = entry.get("content", "").strip()
        if not content:
            continue

        if role == "assistant":
            if (
                not retrying_photos
                and not current_models
                and re.search(
                    r"\b(?:segue|seguem|enviei|mandei)\s+(?:as?\s+)?fotos?\b",
                    _normalize(content),
                )
            ):
                return False
            continue

        if role != "user":
            continue

        if rules._is_image_history_entry(content):
            # The visual description of an image sent by the customer can
            # mention a product and the word "imagem". Only its actual caption
            # can express a photo request; the model detected in the image
            # cannot turn the image into a request to send product photos.
            caption = re.search(
                r"(?im)^Legenda da imagem:\s*(.*?)(?=^Descricao visual da imagem recebida:|\Z)",
                content,
                flags=re.DOTALL,
            )
            content = caption.group(1).strip() if caption else ""
            if not content:
                continue

        if rules._is_photo_request(content):
            photo_families = set(_catalog_families(content))
            return not bool(
                current_families and photo_families and current_families.isdisjoint(photo_families)
            )

        normalized = _normalize(content)
        if normalized in condition_only:
            continue
        if catalog_request.search(normalized):
            return False
    return False


def photo_option_rows(history) -> list[str]:
    if not history or history[-1].get("role") != "assistant":
        return []
    prompt = history[-1].get("content", "")
    section = re.search(
        r"em mais de uma opção:\n((?:• [^\n]+\n)+)"
        r"(?:Qual capacidade você quer que eu envie nas fotos|Qual opção você quer ver nas fotos)\?",
        prompt,
    )
    return section[1].splitlines() if section else []


def photo_option_index(text, history) -> int | None:
    if not photo_option_rows(history):
        return None
    match = re.fullmatch(r"(?:a )?(primeira|segunda|terceira|quarta|quinta)(?: opcao)?", _normalize(text))
    if not match:
        return None
    return ("primeira", "segunda", "terceira", "quarta", "quinta").index(match[1])


def _is_photo_context_followup(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    """Keep a previous photo request active while the customer clarifies it."""
    import app.agent as rules

    if photo_option_index(text, history) is not None:
        return True
    if not _has_photo_request_in_history(history, current_text=text):
        return False
    normalized = _normalize(text)
    if not normalized or rules._is_screen_size_question(text):
        return False
    if rules._has_installment_model_prompt(history) and (
        re.search(r"\b(?:simul\w*|sublim\w*|calcul\w*|parcel\w*)\b", normalized)
        or re.search(r"\b(?:1[0-8]|[1-9])\s*(?:x|vezes)\b", normalized)
    ):
        return False
    if normalized in {
        "usado",
        "usada",
        "seminovo",
        "seminova",
        "semi novo",
        "semi nova",
    }:
        return True
    if re.fullmatch(
        r"(?:e\s+)?(?:(?:o|os|a|as)\s+)?"
        r"(?:semi\s+nov[oa]s?|seminov[oa]s?|usad[oa]s?|lacrad[oa]s?|nov[oa]s?)"
        r"(?:\s+(?:ali|dali|da\s+lista|de\s+antes))?",
        normalized,
    ):
        return True
    if rules._requested_capacity_keys(text):
        return True
    if re.fullmatch(
        r"(?:eu\s+)?vi\s+que\s+(?:voce|voces|vc)\s+tem",
        normalized,
    ) or re.fullmatch(
        r"(?:eu\s+)?vi\s+(?:ali\s+)?que\s+tem\s+(?:um\s+)?"
        r"(?:iphone\s*)?\d{1,2}"
        r"(?:\s+(?:pro\s+max|pro|max|plus|mini|air|e))?"
        r"(?:\s+[a-z]+)?",
        normalized,
    ):
        return True
    if _requested_iphone_model_keys(text):
        # A customer can extend a photo request with another explicit model
        # without repeating "foto", e.g. "e do 14 pro max e do 15 pro max".
        # Keep availability/price questions on their normal route instead of
        # treating them as a request to send the previous photo context.
        return not bool(
            re.search(
                r"\b(?:tem|teria|disponivel|disponibilidade|estoque|vende|"
                r"vender|possui|valor|valores|preco|precos|custa|quanto)\b",
                normalized,
            )
        )
    return False


def _recent_photographed_product(
    history: list[dict[str, str]] | None,
) -> str | None:
    """Recover the variant from the last single-product photo reply."""
    import app.agent as rules

    for entry in reversed((history or [])[-12:]):
        content = _normalize(entry.get("content", ""))
        if entry.get("role") == "assistant":
            for line in reversed(entry.get("content", "").splitlines()):
                photo = re.fullmatch(r"claro! seguem as fotos do (.+)\.", _normalize(line))
                if photo and len(_requested_iphone_model_keys(photo[1])) == 1:
                    return photo[1]
        elif rules._is_explicit_photo_request(content):
            break
    return None

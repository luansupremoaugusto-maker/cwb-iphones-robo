from __future__ import annotations

import asyncio
import re
import unicodedata
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from typing import Any

from app.adapters.mercado_phone import InventoryCache, score_item
from app.adapters.mercado_phone_files import MAX_PRODUCT_PHOTOS, extract_file_urls, list_product_files
from app.capacity import capacity_free_name, capacity_sort_key, product_model_sort_key
from app.config import Settings
from app.installments import (
    simulate_installment,
    simulate_installment_table,
    simulate_installment_table_with_entry,
    simulate_installment_with_entry,
)


# Preserve the spelling of "16e como ..." when splitting digits from words.
# Only a separate "e" can introduce the next question.
_QUESTION_START = r"(?:como|quanto|qual|quais|quando|onde|tem|voces|aceita|faz|pode|queria|gostaria)\b"
_QUESTION_AFTER_MODEL = rf"(?!(?<=\s)e\s+{_QUESTION_START})"


def _normalize(value: str) -> str:
    # Keep the Portuguese copula in phrases such as "15 é original" from
    # becoming the model alias "15 e" during accent removal.
    value = re.sub(r"(?<=\d)\s+é\b", " __copula__ ", value or "", flags=re.IGNORECASE)
    without_accents = "".join(
        char for char in unicodedata.normalize("NFKD", value) if not unicodedata.combining(char)
    )
    normalized = re.sub(r"\s+", " ", without_accents).strip().lower()
    normalized = re.sub(rf"(?<=\d)(?!e\s+{_QUESTION_START})(?=[a-z])", " ", normalized)
    return re.sub(r"\bpro[\W_]*max\b", "pro max", normalized)


def _score_text(value: Any) -> str:
    """Normalize search text while treating punctuation as a separator."""
    return re.sub(r"[^a-z0-9]+", " ", _normalize(str(value or ""))).strip()


def _catalog_color_key(value: Any) -> str:
    normalized = _score_text(value)
    aliases = {
        "amarela": "amarelo",
        "branca": "branco",
        "dourada": "dourado",
        "prata": "prateado",
        "prateada": "prateado",
        "preta": "preto",
        "roxa": "roxo",
        "vermelha": "vermelho",
    }
    return " ".join(aliases.get(word, word) for word in normalized.split())


_INSTALLMENT_CONDITION_OVERRIDE_RE = re.compile(
    r"(?im)^\s*__installment_condition_override__\s*:\s*(used|sealed)\s*$"
)


_MODEL_PATTERN = re.compile(
    r"\b(?:iphone\s*)?(?:(?P<number>\d{1,2})"
    r"(?:\s*(?P<variant>pro\s+max|pro|max|plus|mini|air|"
    rf"{_QUESTION_AFTER_MODEL}e(?!\s+(?:(?:o|a|um|uma|do|da|dos|das|no|na)\s+)?"
    r"(?:iphone\s*)?\d{1,2}\b"
    r"|\s+eu\b)))?|"
    r"(?P<legacy>xr|(?<=iphone )(?:air|duo)))\b",
    flags=re.IGNORECASE,
)

_REVERSED_IPHONE_MODEL_PATTERN = re.compile(
    r"\biphones?\s+(?P<variant>pro\s+max|pro|max|plus|mini|air|e)\s+"
    r"(?P<number>1[0-9])\b",
    flags=re.IGNORECASE,
)

def _canonicalize_reversed_iphone_models(text: str) -> str:
    return _REVERSED_IPHONE_MODEL_PATTERN.sub(
        lambda match: f"iphone {match['number']} {match['variant']}",
        text,
    )

_SHARED_MODEL_VARIANT_PATTERN = re.compile(
    r"(?<!\w)(?P<numbers>1[0-9](?:\s+1[0-9]|\s*(?:[,/;]|\b(?:e|ou|or)\b)\s*1[0-9])+)"
    r"\s+(?P<variant>pro\s+max|pro|max|plus|mini|air|"
    rf"{_QUESTION_AFTER_MODEL}e(?!\s+(?:(?:o|a|um|uma|do|da|dos|das|no|na)\s+)?"
    r"(?:iphone\s*)?\d{1,2}\b))\b",
    flags=re.IGNORECASE,
)

_SHARED_MODEL_SUFFIX_PATTERN = re.compile(
    r"(?<!\w)(?:iphones?\s*)?(?P<number>1[0-9])\s+pro\s*/\s*pro\s+max\b",
    flags=re.IGNORECASE,
)

_SHARED_PRO_MAX_CONJUNCTION_PATTERN = re.compile(
    r"(?<!\w)(?P<number>1[0-9])\s+pro\s+(?:e|ou|or)\s+(?:(?:o|a)\s+)?pro\s+max\b",
    flags=re.IGNORECASE,
)

_MODEL_OR_NORMAL_ALTERNATIVE_PATTERN = re.compile(
    r"\b(?:iphone\s*)?(?P<number>1[0-9])\s+"
    r"(?P<variant>pro\s+max|pro|max|plus|mini|air)\s+"
    r"(?:ou|e|or)\s+(?:(?:o|a)\s+)?(?:iphone\s*)?"
    r"(?:normal|comum|base)\b",
    flags=re.IGNORECASE,
)

_NORMAL_AND_SHARED_PRO_MAX_PATTERN = re.compile(
    r"\b(?P<number>1[0-9])\s+(?:o\s+)?normal\s+(?P<join>e|ou|or)\s+"
    r"(?:(?:o|a)\s+)?pro\s+max\b",
    flags=re.IGNORECASE,
)

_IPHONE_RANGE_VARIANTS = r"pro\s+max|pro|max|plus|mini"
_NAMED_MONTH_SUFFIX = re.compile(
    r"\s+de\s+(?:janeiro|fevereiro|marco|abril|maio|junho|julho|"
    r"agosto|setembro|outubro|novembro|dezembro)\b"
)
_IPHONE_MODEL_RANGE_PATTERN = re.compile(
    r"(?<!\w)(?:iphones?\s*)?(?P<start>1[0-9])"
    rf"(?:\s+(?P<start_variant>{_IPHONE_RANGE_VARIANTS}))?\s+"
    r"(?P<range_marker>ate|ao|a)\s+(?:(?:o|a)\s+)?"
    r"(?:iphones?\s*)?(?P<end>1[0-9])\b"
    r"(?![.,/]\d|\s*%|\s*(?:mil|k|reais?|x|vezes|parcelas?|gb|tb|"
    r"dias?|semanas?|meses?|horas?|anos?|unidades?|aparelhos?|celulares?|telefones?)\b)"
    rf"(?:\s+(?P<end_variant>{_IPHONE_RANGE_VARIANTS})\b)?",
)


def _closed_iphone_model_range(
    normalized: str,
) -> tuple[re.Match[str], str] | None:
    """Find a bounded range within one iPhone variant, not a price ceiling."""
    families = _catalog_families(normalized)
    if families and "iphone" not in families:
        return None
    has_iphone = "iphone" in families
    for match in _IPHONE_MODEL_RANGE_PATTERN.finditer(normalized):
        prefix = normalized[:match.start()]
        if re.search(r"\bdias?\s+$|r\$\s*$", prefix):
            continue
        if not has_iphone and _NAMED_MONTH_SUFFIX.match(normalized, match.end()):
            continue
        if not has_iphone and not (
            re.fullmatch(r"\s*(?:(?:de|do|da)\s+)?", prefix)
            or re.search(
                r"\b(?:precos?|valores?|modelos?|geracoes?|opcoes?)"
                r"\s+(?:(?:a partir\s+)?(?:de|do|da)\s+)?$",
                prefix,
            )
        ):
            # An unlabelled span needs a catalog cue or a standalone range.
            continue
        if int(match["start"]) > int(match["end"]):
            continue
        variants = {
            " ".join(variant.split())
            for variant in (match["start_variant"], match["end_variant"])
            if variant
        }
        family_variant = re.search(
            rf"\biphones?\s+({_IPHONE_RANGE_VARIANTS})\s+"
            r"(?:(?:a\s+partir\s+(?:de|do|da)|do|de|da)\s+)?"
            r"(?:iphones?\s*)?$",
            prefix,
        )
        if family_variant:
            variants.add(" ".join(family_variant[1].split()))
        if len(variants) <= 1:
            return match, next(iter(variants), "")
    return None


_IPHONE_MODEL_VARIANT_RANK = {
    "": 0,
    "mini": 1,
    "e": 1,
    "plus": 2,
    "air": 2,
    "pro": 3,
    "max": 3,
    "pro max": 4,
}

_PRICE_THOUSANDS_SUFFIX_RE = re.compile(r"^[.,]\d{3}(?:[.,]\d{2})?\b")


def _is_price_fragment(text: str, match: re.Match[str]) -> bool:
    """Keep amounts such as 7.040 or 3 mil from becoming model numbers."""
    suffix = text[match.end() :]
    return bool(
        _PRICE_THOUSANDS_SUFFIX_RE.match(suffix)
        or re.match(r"\s+(?:mil|reais?)\b", suffix)
    )


def _is_battery_health_number(value: str, match: re.Match[str]) -> bool:
    """Keep a battery percentage from being parsed as another iPhone model."""
    before = value[max(0, match.start() - 48) : match.start()]
    after = value[match.end() : match.end() + 48]
    return bool(
        re.search(
            r"\b(?:baterias?|bat|battery(?:\s+health)?)"
            r"\s*(?:(?:de|em|com)\s*)?(?::|-)?\s*$",
            before,
        )
        or re.match(
            r"\s*(?:(?:de|da|com)\s+)?(?:baterias?|bat|battery(?:\s+health)?)\b",
            after,
        )
        or re.match(r"\s*(?:de\s+)?saude(?:\s+da)?\s+bateria\b", after)
    )


def _model_key(value: Any) -> tuple[int | str, str] | None:
    """Return the last explicit iPhone model/variant mentioned in a text."""
    normalized = _normalize(value)
    reversed_matches = list(_REVERSED_IPHONE_MODEL_PATTERN.finditer(normalized))
    if reversed_matches:
        match = reversed_matches[-1]
        return int(match.group("number")), " ".join(match.group("variant").split()).lower()
    matches = list(_MODEL_PATTERN.finditer(normalized))
    if not matches:
        return None

    def is_usable(match: re.Match[str]) -> bool:
        # Battery percentages, installment counts, and other numeric details
        # can appear after the model in an assistant summary. They are not
        # product models and must not replace an explicit iPhone reference.
        # The fractional part of a quoted price (for example the "00" in
        # "3050,00") is another numeric detail, not a model number.
        if (
            match.start() >= 2
            and normalized[match.start() - 1] in ".,"
            and normalized[match.start() - 2].isdigit()
        ):
            return False
        if _is_battery_health_number(normalized, match) or _is_price_fragment(
            normalized, match
        ):
            return False
        suffix = normalized[match.end() :]
        model_number = match.group("number")
        if (
            match.group(0).lower().startswith("iphone")
            and model_number is not None
            and 11 <= int(model_number) <= 20
            and re.match(r"\s*tb\b", suffix)
        ):
            # "iPhone 17 tb?" means the iPhone 17 "também?" in customer
            # messages; it is not a 17 TB storage specification.
            return True
        return not re.match(r"\s*(?:%|gb|tb|g|t|x|vezes?|parcel\w*)(?!\w)", suffix)

    usable_matches = [match for match in matches if is_usable(match)]
    if not usable_matches:
        return None
    explicit_iphone = [
        match
        for match in matches
        if match.group(0).lower().startswith("iphone") and is_usable(match)
    ]
    match = (explicit_iphone or usable_matches)[-1]
    legacy = match.group("legacy")
    if legacy:
        return legacy.lower(), ""
    variant = " ".join((match.group("variant") or "").split()).lower()
    return int(match.group("number")), variant


def _is_iphone_catalog_item(item: Any) -> bool:
    text = _score_text(
        f"{getattr(item, 'name', '')} {getattr(item, 'description', '')} {getattr(item, 'search_text', '')}"
    )
    return bool(re.search(r"\biphones?\b", text))


_CATALOG_FAMILY_PATTERNS = (
    ("iphone", r"\biphones?\b"),
    ("ipad", r"\bipads?\b"),
    ("macbook", r"\bmac(?:books?)?\b"),
    ("airpods", r"\bairpods?\b|\bair pods\b"),
    ("apple_watch", r"\bapple watch(?:es|s)?\b"),
)


def _catalog_families(value: Any) -> tuple[str, ...]:
    normalized = _score_text(value)
    return tuple(
        family
        for family, pattern in _CATALOG_FAMILY_PATTERNS
        if re.search(pattern, normalized)
    )


def _catalog_family(value: Any) -> str | None:
    families = _catalog_families(value)
    return families[0] if families else None


def _matches_requested_family(query: str, item: Any) -> bool:
    requested_families = _catalog_families(query)
    if not requested_families or _is_accessory_catalog_query(query):
        return True
    item_text = (
        f"{getattr(item, 'name', '')} {getattr(item, 'description', '')} "
        f"{getattr(item, 'search_text', '')}"
    )
    return _catalog_family(item_text) in requested_families


def _requested_iphone_model_key(value: Any) -> tuple[int | str, str] | None:
    normalized = _score_text(value)
    if re.search(r"\biphones?\b", normalized) and not re.search(
        r"\biphones?\s+(?:\d{1,2}e?\b|(?:xr|air|duo)\b)", normalized
    ) and not _REVERSED_IPHONE_MODEL_PATTERN.search(normalized):
        return None
    target = _model_key(value)
    if target is None:
        return None
    if any(family != "iphone" for family in _catalog_families(normalized)):
        return None
    return target


def _strip_installment_count_list(value: Any) -> str:
    normalized = _normalize(value)
    if not re.search(r"\b(?:simul\w*|calcul\w*|parcel\w*)\b", normalized):
        return normalized

    count = r"(?:1[0-8]|[1-9])"
    separator = r"(?:\s*[,/]\s*|\s+(?:e|ou)\s+)"
    count_list = re.compile(
        rf"\b{count}(?:\s*x)?(?:{separator}{count}(?:\s*x)?)*"
        rf"{separator}{count}\s*x\b"
    )
    return count_list.sub(" ", normalized, count=1)


_COMMON_CATALOG_COLOR_NAMES = (
    "azul claro",
    "azul escuro",
    "azul intenso",
    "azul ultramarino",
    "roxo profundo",
    "preto espacial",
    "titânio natural",
    # Customers often shorten the titanium color to just "natural".
    "natural",
    "titânio deserto",
    "titânio azul",
    "titânio branco",
    "titânio preto",
    "meia noite",
    "ultramarino",
    "estelar",
    "roxo",
    "roxa",
    "azul",
    "preto",
    "preta",
    "branco",
    "branca",
    "verde",
    "rosa",
    "amarelo",
    "amarela",
    "vermelho",
    "vermelha",
    "laranja",
    "dourado",
    "dourada",
    "prata",
    "prateado",
    "prateada",
    "cinza",
    "grafite",
    "bege",
    "marrom",
    "purple",
    "blue",
    "black",
    "white",
    "green",
    "pink",
    "midnight",
    "starlight",
    "ultramarine",
)


_CATALOG_COLOR_PATTERN = "|".join(
    re.escape(_normalize(color)) for color in _COMMON_CATALOG_COLOR_NAMES
)


def _normalize_iphone_list_separators(text: str) -> str:
    """Restore omitted commas in model lists such as '12 13 e 14'."""
    model = r"(?:iphone\s*)?1\d(?:\s*(?:pro max|pro|plus|mini|air)|e)?\b"
    return re.sub(
        rf"\b({model})\s+(?=(?:{model}\s+)+(?:e|ou)\s+{model}"
        r"(?!\s*(?:%|x\b|vezes\b|parcel\w*|horas\b|hrs?\b|reais\b|gb\b)))",
        r"\1, ",
        text,
    )


def _requested_iphone_model_keys(value: Any) -> tuple[tuple[int | str, str], ...]:
    """Return all iPhone models joined as alternatives in a request."""
    normalized = _strip_installment_count_list(value)
    line_aware_normalized = _normalize(
        str(value or "")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", " __linebreak__ ")
    )
    line_aware_normalized = _strip_installment_count_list(line_aware_normalized)
    line_aware_normalized = _canonicalize_reversed_iphone_models(line_aware_normalized)
    line_aware_normalized = _normalize_iphone_list_separators(line_aware_normalized)
    if any(family != "iphone" for family in _catalog_families(normalized)):
        return ()

    line_aware_normalized = _SHARED_PRO_MAX_CONJUNCTION_PATTERN.sub(
        lambda match: (
            f"{match.group('number')} pro e {match.group('number')} pro max"
        ),
        line_aware_normalized,
    )
    line_aware_normalized = _NORMAL_AND_SHARED_PRO_MAX_PATTERN.sub(
        lambda match: (
            f"{match.group('number')} {match.group('join')} o "
            f"{match.group('number')} pro max"
        ),
        line_aware_normalized,
    )

    # Autocorrect can turn the conjunction into "�" between two models.
    line_aware_normalized = re.sub(
        r"\b(1[0-9])\s+__copula__\s+(?=(?:iphone\s*)?1[0-9]\s+disponive(?:l|is)\b)",
        r"\1 e ",
        line_aware_normalized,
    )
    shared_suffix = _SHARED_MODEL_SUFFIX_PATTERN.search(line_aware_normalized)
    if shared_suffix:
        number = int(shared_suffix.group("number"))
        line_aware_normalized = (
            line_aware_normalized[: shared_suffix.start()]
            + f"{number} pro e {number} pro max"
            + line_aware_normalized[shared_suffix.end() :]
        )

    model_or_normal = _MODEL_OR_NORMAL_ALTERNATIVE_PATTERN.search(
        line_aware_normalized
    )
    if model_or_normal:
        number = int(model_or_normal.group("number"))
        variant = " ".join(model_or_normal.group("variant").split()).lower()
        return ((number, variant), (number, ""))

    model_range = _closed_iphone_model_range(line_aware_normalized)
    if model_range:
        span, variant = model_range
        return tuple(
            (number, variant)
            for number in range(int(span["start"]), int(span["end"]) + 1)
        )

    shared_variant = _SHARED_MODEL_VARIANT_PATTERN.search(line_aware_normalized)
    if shared_variant:
        variant = " ".join(shared_variant.group("variant").split()).lower()
        numbers = [int(number) for number in re.findall(r"1[0-9]", shared_variant.group("numbers"))]
        if len(set(numbers)) > 1:
            return tuple((number, variant) for number in numbers)

    target = _requested_iphone_model_key(line_aware_normalized)
    if target is None and not re.search(r"\biphones?\b", normalized):
        return ()

    line_targets: list[tuple[int | str, str]] = []
    for raw_line in str(value or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = re.sub(r"^\s*[-•*]\s*", "", raw_line)
        line_normalized = _normalize(line)
        if not re.match(
            r"^\s*(?:iphone\s+(?:\d{1,2}e?\b|(?:xr|air|duo)\b)|"
            r"\d{1,2}\s+(?:pro\s+max|pro|max|plus|mini|air|e)\b)",
            line_normalized,
        ):
            continue
        line_target = _requested_iphone_model_key(line)
        if line_target is not None and line_target not in line_targets:
            line_targets.append(line_target)
    if len(line_targets) > 1:
        return tuple(line_targets)

    matches = list(_MODEL_PATTERN.finditer(line_aware_normalized))

    def is_usable(match: re.Match[str]) -> bool:
        suffix = line_aware_normalized[match.end() :]
        return not (
            _is_battery_health_number(line_aware_normalized, match)
            or _is_price_fragment(line_aware_normalized, match)
            or re.match(r"\s*(?:%|gb|tb|g|t|x|vezes?|parcel\w*)(?!\w)", suffix)
        )

    def key_for(match: re.Match[str]) -> tuple[int | str, str]:
        legacy = match.group("legacy")
        if legacy:
            return legacy.lower(), ""
        variant = " ".join((match.group("variant") or "").split()).lower()
        return int(match.group("number")), variant

    explicit_iphone = [
        match
        for match in matches
        if match.group(0).lower().startswith("iphone") and is_usable(match)
    ]
    if explicit_iphone:
        selected = [key_for(explicit_iphone[0])]
        previous = explicit_iphone[0]
        candidate_matches = matches
    else:
        usable_matches = [match for match in matches if is_usable(match)]
        if not usable_matches:
            return (target,) if target is not None else ()
        selected = [key_for(usable_matches[0])]
        previous = usable_matches[0]
        candidate_matches = usable_matches[1:]

    for match in candidate_matches:
        if match.start() <= previous.end() or not is_usable(match):
            continue
        separator = line_aware_normalized[previous.end() : match.start()]
        # Chat messages often omit "GB" when capacity precedes another model.
        if not re.fullmatch(
            r"\s*[.!?]*\s*(?:\d+(?:[.,]\d+)?\s*(?:gb|tb|g|t)\s*)?"
            r"(?:(?:1024|512|256|128|64|32)\s*)?"
            r"(?:\d{1,3}\s*%\s*)?"
            r"(?:(?:(?:semi[\s-]*)?nov[oa]s?|usad[oa]s?|lacrad[oa]s?)[?!.,;:]*\s*)?"
            r"(?:\d{1,3}\s*%\s*)?"
            rf"(?:(?:{_CATALOG_COLOR_PATTERN})\s+(?=(?:e|ou|or)\b))?"
            r"(?:(?:__linebreak__\s*)?(?:,\s*)?(?:ou|o|e|or)(?:\s+(?:o|a|um|uma|do|da|dos|das|no|na))?\s*(?:iphone\s*)?|[/,;]|__linebreak__)\s*",
            separator,
        ):
            continue
        model_key = key_for(match)
        if model_key not in selected:
            selected.append(model_key)
        previous = match

    inherited_variant = re.match(
        r"\s*(?:ou|e|or)(?:\s+(?:o|a|um|uma|do|da|dos|das|no|na))?\s*(?:iphone\s*)?"
        r"(?P<variant>pro\s+max|pro)\b",
        line_aware_normalized[previous.end() :],
        flags=re.IGNORECASE,
    )
    if inherited_variant:
        inherited_key = (
            selected[-1][0],
            " ".join(inherited_variant.group("variant").split()).lower(),
        )
        if inherited_key not in selected:
            selected.append(inherited_key)

    if len(selected) == 1:
        if target is not None:
            return (target,)
        model_number, model_variant = selected[0]
        detached_model_after_iphone = bool(
            model_variant
            and re.search(
                rf"\biphones?\b.{{0,48}}\b{re.escape(str(model_number))}\s+"
                rf"{re.escape(model_variant)}\b",
                line_aware_normalized,
            )
        )
        return tuple(selected) if detached_model_after_iphone else ()
    if target is not None and target not in selected and not any(
        model[0] == target[0] for model in selected
    ):
        selected.append(target)
    return tuple(selected)


_IPAD_MODEL_REFERENCE_PATTERN = re.compile(r"\bipad\s+(?P<model>air|pro|mini|\d{1,2})\b")
_IPAD_SHARED_MODEL_NUMBER_PATTERN = re.compile(
    r"\b(?:ou|e|or)(?:\s+(?:o|a|um|uma))?\s+(?P<number>\d{1,2})\b"
)


def _requested_ipad_model_keys(value: Any) -> tuple[str, ...]:
    """Return explicitly named iPad base models and model families."""
    normalized = _score_text(value)
    matches = list(_IPAD_MODEL_REFERENCE_PATTERN.finditer(normalized))
    selected: list[str] = []
    for index, match in enumerate(matches):
        model = match.group("model")
        if model not in selected:
            selected.append(model)

        if model.isdigit():
            next_start = (
                matches[index + 1].start() if index + 1 < len(matches) else len(normalized)
            )
            between = normalized[match.end() : next_start]
            shorthand = _IPAD_SHARED_MODEL_NUMBER_PATTERN.search(between)
            if shorthand and shorthand.group("number") not in selected:
                selected.append(shorthand.group("number"))

    return tuple(selected)


_MACBOOK_MODEL_REFERENCE_PATTERN = re.compile(
    r"\bmacbooks?\s+(?P<model>air|pro|neo)\b"
)


def _requested_macbook_model_keys(value: Any) -> tuple[str, ...]:
    """Return explicitly named MacBook model families."""
    normalized = _score_text(value)
    return tuple(
        dict.fromkeys(
            match.group("model")
            for match in _MACBOOK_MODEL_REFERENCE_PATTERN.finditer(normalized)
        )
    )


_APPLE_WATCH_MODEL_PATTERN = re.compile(
    r"\b(?P<watch>(?:apple\s+)?watch\s+)?"
    r"(?P<family>series|se|ultra)"
    r"(?:\s*(?P<number>\d{1,2})\b(?!\s*mm\b))?"
    r"(?:\s+(?P<size>\d{2})\s*mm)?\b"
)


def _requested_apple_watch_model_keys(
    value: Any,
    *,
    allow_bare: bool = False,
) -> tuple[tuple[str, str, str | None], ...]:
    """Return named Apple Watch models and optional case sizes in a request."""
    normalized = _score_text(value)
    requested: list[tuple[str, str, str | None]] = []
    for match in _APPLE_WATCH_MODEL_PATTERN.finditer(normalized):
        watch, family, number, size = match.groups()
        if not watch and not allow_bare:
            continue
        if number is None and not (watch and family == "se"):
            continue
        key = (family, number or "", size)
        if key not in requested:
            requested.append(key)
    return tuple(requested)


def _apple_watch_size_key(value: Any) -> str | None:
    match = re.search(r"\b(?P<size>\d{2})\s*mm\b", _score_text(value))
    return match.group("size") if match else None


def _matches_requested_apple_watch_model(
    requested_models: tuple[tuple[str, str, str | None], ...],
    item: Any,
) -> bool:
    """Match the named watch model and case size without treating size as storage."""
    item_text = " ".join(
        str(value or "")
        for value in (
            getattr(item, "name", ""),
            getattr(item, "description", ""),
            getattr(item, "search_text", ""),
        )
    )
    item_models = _requested_apple_watch_model_keys(item_text, allow_bare=True)
    if not item_models:
        return False
    item_model = item_models[0]
    item_size = _apple_watch_size_key(
        getattr(item, "capacity", None) or getattr(item, "name", "")
    ) or item_model[2]
    return any(
        item_model[0] == family
        and (not number or item_model[1] == number)
        and (size is None or item_size == size)
        for family, number, size in requested_models
    )


def _requested_iphone_model_floor(value: Any) -> tuple[int, str] | None:
    """Return the lowest iPhone model requested by an open-ended range."""
    if _closed_iphone_model_range(_normalize(str(value or ""))) is not None:
        return None
    normalized = _score_text(value)
    if not re.search(r"\biphones?\b", normalized):
        return None
    match = re.search(
        r"\biphones?\s+(?P<number>\d{1,2})"
        r"(?:\s+(?P<variant>pro\s+max|pro))?\s+"
        r"(?:pra|para)\s+cima\b",
        normalized,
    )
    if match is None:
        match = re.search(
            r"\ba\s+partir\s+(?:de|do|da)\s+(?:iphones?\s+)?"
            r"(?P<number>\d{1,2})(?:\s+(?P<variant>pro\s+max|pro))?\b",
            normalized,
        )
    if not match:
        return None
    variant = " ".join((match.group("variant") or "").split())
    return int(match.group("number")), variant


def _matches_requested_model(query: str, item: Any) -> bool:
    if _is_accessory_catalog_query(query):
        return _is_sealed_accessory_item(item) and _matches_requested_accessory(query, item)
    requested_families = _catalog_families(query)
    if not _matches_requested_family(query, item):
        return False
    item_text = " ".join(
        str(value or "")
        for value in (
            getattr(item, "name", ""),
            getattr(item, "description", ""),
            getattr(item, "search_text", ""),
        )
    )
    item_family = _catalog_family(getattr(item, "name", "")) or _catalog_family(item_text)
    floor = _requested_iphone_model_floor(query)
    if floor is not None:
        if item_family == "iphone":
            item_model = _model_key(getattr(item, "name", ""))
            return (
                _is_iphone_catalog_item(item)
                and item_model is not None
                and isinstance(item_model[0], int)
                and (
                    item_model[0] > floor[0]
                    or (
                        item_model[0] == floor[0]
                        and _IPHONE_MODEL_VARIANT_RANK.get(item_model[1], -1)
                        >= _IPHONE_MODEL_VARIANT_RANK.get(floor[1], -1)
                    )
                )
            )
        if item_family not in requested_families:
            return False
    targets = _requested_iphone_model_keys(query)
    if targets and item_family == "iphone":
        return _is_iphone_catalog_item(item) and _model_key(getattr(item, "name", "")) in targets
    if targets and item_family not in requested_families:
        return False
    ipad_targets = _requested_ipad_model_keys(query)
    if ipad_targets and item_family == "ipad":
        item_ipad_models = _requested_ipad_model_keys(getattr(item, "name", ""))
        return bool(set(ipad_targets).intersection(item_ipad_models))
    if ipad_targets and item_family not in requested_families:
        return False
    macbook_targets = _requested_macbook_model_keys(query)
    if macbook_targets and item_family == "macbook":
        item_macbook_models = _requested_macbook_model_keys(getattr(item, "name", ""))
        return bool(set(macbook_targets).intersection(item_macbook_models))
    if macbook_targets and item_family not in requested_families:
        return False
    return True


def _capacity_key(value: Any) -> str | None:
    """Normalize explicit storage capacities, including bare common values."""
    normalized = _score_text(value)
    match = re.search(r"\b(\d+(?:\.\d+)?)\s*(gb|tb|g)\b", normalized)
    if match:
        number = match.group(1)
        unit = "tb" if match.group(2).lower() == "tb" else "gb"
        if number.endswith(".0"):
            number = number[:-2]
        # Customers sometimes call the iPhone's 512 GB option "500 GB".
        if unit == "gb" and number == "500":
            number = "512"
        return f"{number}{unit}"
    for number in ("1024", "512", "256", "128", "64", "32"):
        if re.search(rf"\b{number}\b", normalized):
            return f"{number}gb"
    return None


def _explicit_capacity_hint(value: Any) -> str | None:
    match = re.search(
        r"(?im)^\s*capacidade\s+solicitada\s*:\s*(?P<value>[^\n]+)",
        str(value or ""),
    )
    return _capacity_key(match.group("value")) if match else None


def _battery_key(value: Any) -> float | None:
    try:
        number = float(str(value).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None
    return round(number, 2) if 0 <= number <= 100 else None


def _requested_battery_health(value: Any) -> float | None:
    normalized = _score_text(value)
    matches = [
        (match.start(), match.group(1))
        for match in re.finditer(
            r"(?:saude\s+(?:da\s+)?bateria|bateria|bat|battery\s*health)"
            r"\s*(?:de|em|com|:|-)?\s*(\d{1,3}(?:[.,]\d+)?)\s*%?",
            normalized,
            flags=re.IGNORECASE,
        )
    ]
    # Customers also describe the percentage as "91 de bateria".
    matches.extend(
        (match.start(), match.group(1))
        for match in re.finditer(
            r"\b(\d{1,3}(?:[.,]\d+)?)\s+de\s+bateria\b",
            normalized,
            flags=re.IGNORECASE,
        )
    )
    matches.extend(
        (match.start(), match.group(1))
        for match in re.finditer(
            r"\b(\d{1,3}(?:[.,]\d+)?)\s+(?:(?:a|de)\s+)?"
            r"saude(?:\s+da)?\s+bateria\b",
            normalized,
            flags=re.IGNORECASE,
        )
    )
    if not matches:
        return None
    return _battery_key(max(matches, key=lambda match: match[0])[1])


def _requested_catalog_price_cents(value: Any) -> int | None:
    """Return one unambiguous BRL price explicitly present in the query."""
    matches = re.finditer(
        r"\br\$\s*(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{2}))?\b",
        str(value or ""),
        flags=re.IGNORECASE,
    )
    prices = {
        int(match.group(1).replace(".", "")) * 100 + int(match.group(2) or "00")
        for match in matches
    }
    return next(iter(prices)) if len(prices) == 1 else None


def _catalog_score(query: str, item: Any, *, match_price: bool = False) -> int:
    score = score_item(query, item)
    normalized_query = _score_text(query)
    query_families = _catalog_families(query)
    item_family = _catalog_family(
        f"{getattr(item, 'name', '')} {getattr(item, 'description', '')} {getattr(item, 'search_text', '')}"
    )
    if item_family and item_family in query_families:
        score += 40
    query_tokens = set(normalized_query.split())
    model_phrase = _score_text(item.name)
    model_tokens = model_phrase.split()

    # Match the complete model phrase as written. A standalone conjunction
    # such as the "e" in "branco e preto" must not select "iPhone 17 E".
    if model_phrase and re.search(rf"(?<!\w){re.escape(model_phrase)}(?!\w)", normalized_query):
        score += 500 + len(model_tokens) * 25

    # Customers often omit the brand and type "16e" or "16 pro". Treat the
    # model suffix as an exact alias too, so 16 E cannot lose to 16 Pro merely
    # because both rows contain the digit 16.
    if model_phrase.startswith("iphone "):
        model_alias = model_phrase[len("iphone ") :].strip()
        if model_alias and re.search(rf"(?<!\w){re.escape(model_alias)}(?!\w)", normalized_query):
            score += 450 + len(model_alias.split()) * 25

    # Color is part of the identity when the customer specifies it. Strip the
    # question mark and other punctuation first, then reward an exact match so
    # "16e preto?" cannot tie with the white unit of the same model.
    item_color = _score_text(getattr(item, "color", None) or getattr(item, "colors", None))
    current_photo_color = re.search(
        r"(?im)^\s*foto_cor_atual\s*:\s*(.+?)\s*$",
        str(query or ""),
    )
    if current_photo_color:
        requested_color = _score_text(current_photo_color.group(1))
        if item_color == requested_color:
            score += 1000 + len(item_color.split()) * 20
    elif item_color and re.search(rf"(?<!\w){re.escape(item_color)}(?!\w)", normalized_query):
        score += 300 + len(item_color.split()) * 20

    requested_battery = _requested_battery_health(query)
    if requested_battery is not None and _battery_key(getattr(item, "battery_health", None)) == requested_battery:
        score += 400

    requested_capacity = _explicit_capacity_hint(query)
    item_capacity = _capacity_key(
        getattr(item, "capacity", None) or getattr(item, "name", "")
    )
    if requested_capacity and item_capacity == requested_capacity:
        score += 1000

    # A selected inventory row may share model, color, capacity, and battery
    # health with another unit. Preserve its quoted BRL price to resolve photo
    # follow-ups to the exact row described in the preceding assistant answer.
    if match_price:
        requested_price_cents = _requested_catalog_price_cents(query)
        try:
            item_price_cents = round(float(getattr(item, "price_brl", None)) * 100)
        except (TypeError, ValueError):
            item_price_cents = None
        if requested_price_cents is not None and item_price_cents == requested_price_cents:
            # Price only breaks ties when current selectors such as battery,
            # color, or capacity have not selected a different unit.
            score += 200

    if query_tokens.intersection({"normal", "comum", "base"}):
        variants = {"air", "pro", "max", "mini", "plus", "e"}
        if not any(token in variants for token in model_tokens):
            score += 150

    if item.source == "google_sheets":
        score += 80
    if score <= 0 and item_family == "iphone":
        closed_range = _closed_iphone_model_range(_normalize(query))
        if closed_range is not None:
            match, variant = closed_range
            item_model = _model_key(item.name)
            if item_model in {
                (generation, variant)
                for generation in range(int(match["start"]), int(match["end"]) + 1)
            }:
                score = 1
    return score


def _is_device_item(item: Any) -> bool:
    """Return whether an item belongs to the customer-facing device catalog.

    For Mercado Phone, tipoProdutoDescricao=Celular is intentionally the
    source of truth. The shop groups iPhones, AirPods, Apple Watch, iPad and
    MacBook in that category, so names must not narrow this decision. The BOT
    sheet has no equivalent product-type column, so its Apple-family names are
    retained while obvious accessories remain excluded.
    """

    name = _normalize(getattr(item, "name", ""))
    category = _normalize(getattr(item, "category", ""))
    excluded = (
        "pelicula",
        "capa ",
        "capinha",
        "case",
        "fonte ",
        "cabo ",
        "carregador",
        "protetor",
        "suporte",
    )
    if any(marker in name for marker in excluded):
        return False

    source = getattr(item, "source", "")
    if source == "mercado_phone":
        return category == "celular" or category.startswith("celular ") or category in {
            "celulares",
            "aparelho celular",
            "aparelhos celulares",
            "aparelho de celular",
        }

    if source == "google_sheets":
        return any(marker in name for marker in ("iphone", "ipad", "macbook", "apple watch", "airpods"))

    # Preserve predictable behavior for test fixtures or other approved
    # catalog sources that already expose a device category.
    return category == "celular" or category.startswith("celular ") or any(
        marker in name for marker in ("iphone", "ipad", "macbook", "apple watch", "airpods")
    )


def _is_phone_accessory_context(value: Any) -> bool:
    """Keep a phone question from becoming an accessory search by keyword."""
    normalized = _score_text(value)
    accessory = re.search(r"\b(?:fontes?|carregador(?:es)?)\b", normalized)
    if accessory is None:
        return False

    model_matches = [
        match
        for match in _MODEL_PATTERN.finditer(normalized)
        if match.end() <= accessory.start()
    ]
    if not model_matches:
        return False

    model = model_matches[-1]
    bridge = normalized[model.end() : accessory.start()]
    accessory_tail = normalized[accessory.start() :]
    return bool(
        re.search(r"\b(?:porque|pq|pois|ja|tem|possui|acompanha|vem|inclui|usa)\b", bridge)
        or (
            re.search(r"\b(?:acho\s+melhor|prefiro|escolh\w*|vou\s+de|por\s+causa)\b", normalized[: model.start()])
            and re.search(r"\b(?:tipo\s+c|usb\s+c)\b", accessory_tail)
        )
    )


def _is_accessory_catalog_query(value: Any) -> bool:
    normalized = _score_text(value)
    return bool(
        re.search(r"\b(?:fontes?|carregador(?:es)?)\b", normalized)
        and not _is_phone_accessory_context(normalized)
    )


def _accessory_kind(value: Any) -> str | None:
    normalized = _score_text(value)
    if re.search(r"\b(?:inducao|magnetic\w*|magsafe|wireless|sem\s+fio)\b", normalized):
        return "wireless_charger"
    if re.search(r"\b(?:tipo\s+c|usb\s+c|20w)\b", normalized) or re.search(
        r"\bfontes?\b", normalized
    ):
        return "type_c_charger"
    if re.search(r"\b(?:carregador(?:es)?|fontes?)\b", normalized):
        return "charger"
    if re.search(r"\b(?:capinha|capa|case)\b", normalized):
        return "case"
    return None


def _matches_requested_accessory(query: str, item: Any) -> bool:
    requested_kind = _accessory_kind(query)
    if requested_kind is None:
        return True
    item_text = (
        f"{getattr(item, 'name', '')} {getattr(item, 'description', '')} "
        f"{getattr(item, 'search_text', '')}"
    )
    item_kind = _accessory_kind(item_text)
    if requested_kind == "charger":
        return item_kind in {"charger", "type_c_charger", "wireless_charger"}
    return item_kind == requested_kind


def _is_sealed_accessory_item(item: Any) -> bool:
    if getattr(item, "source", "") != "google_sheets":
        return False
    item_text = _score_text(
        f"{getattr(item, 'name', '')} {getattr(item, 'description', '')} {getattr(item, 'search_text', '')}"
    )
    return _is_accessory_catalog_query(item_text)


def _is_excluded_query(query: str) -> bool:
    normalized = _normalize(query)
    if _is_phone_accessory_context(normalized):
        return False
    return any(
        re.search(rf"\b{re.escape(marker)}\b", normalized) is not None
        for marker in ("pelicula", "capa", "capinha", "case", "fonte", "cabo", "carregador", "protetor", "suporte")
    )


def _is_sale_status(value: Any) -> bool:
    normalized = _normalize(str(value or ""))
    # Keep the short legacy label for older test/API responses, but never use
    # quantity alone: Laboratório, teste and other commercial states are not
    # customer inventory even when their quantity is positive.
    return normalized == "disponivel" or normalized.startswith("disponivel para venda")


def _is_available_item(item: Any) -> bool:
    if not _is_sale_status(getattr(item, "availability", "")):
        return False
    quantity = getattr(item, "quantity", None)
    if quantity is None:
        return not _is_sealed_catalog_item(item)
    try:
        return float(quantity) > 0
    except (TypeError, ValueError):
        return False


def _requested_condition_occurrences(value: Any) -> list[tuple[int, str]]:
    normalized = _score_text(value)
    markers = (
        ("lacrado", "sealed"),
        ("lacrados", "sealed"),
        ("encomenda", "sealed"),
        ("encomendas", "sealed"),
        ("seminovo", "used"),
        ("seminovos", "used"),
        ("semi novo", "used"),
        ("semi novos", "used"),
        ("usado", "used"),
        ("usados", "used"),
    )
    return [
        (match.start(), condition)
        for marker, condition in markers
        for match in re.finditer(rf"\b{re.escape(marker)}\b", normalized)
    ]


def _requested_photo_condition(value: Any) -> str | None:
    """Return the last explicit condition in a photo lookup context."""
    occurrences = _requested_condition_occurrences(value)
    if not occurrences:
        return None
    return max(occurrences, key=lambda item: item[0])[1]


def _requested_availability_condition(value: Any) -> str | None:
    """Filter by condition only when availability asks for one condition."""
    occurrences = _requested_condition_occurrences(value)
    normalized = _score_text(value)
    occurrences.extend(
        (match.start(), "used")
        for match in re.finditer(r"\bsemis?\b", normalized)
    )
    without_semi_novo = re.sub(r"\bsemi\s+nov[oa]s?\b", " ", normalized)
    without_accessory_new = re.sub(
        r"\b(?:acompanha\w*|inclui\w*)\b(?:\s+\w+){0,8}\s+nov[oa]s?\b",
        " ",
        without_semi_novo,
    )
    without_accessory_new = re.sub(
        r"\b(?:cabos?|fontes?|carregador(?:es)?|acessorios?)\b(?:\s+\w+){0,3}\s+nov[oa]s?\b",
        " ",
        without_accessory_new,
    )
    occurrences.extend(
        (match.start(), "sealed")
        for match in re.finditer(r"\bnov[oa]s?\b", without_accessory_new)
    )
    if len({condition for _position, condition in occurrences}) > 1:
        # Availability can request one condition and ask for the other as a
        # fallback. Keep both through the search so AgentService can apply
        # its complete requested-condition set after model matching.
        return None
    if not occurrences:
        return None
    return max(occurrences, key=lambda item: item[0])[1]


def _is_sealed_catalog_item(item: Any) -> bool:
    source = _normalize(str(getattr(item, "source", "") or "")).replace("_", " ")
    condition = _normalize(str(getattr(item, "condition", "") or ""))
    return source == "google sheets" or "lacrado" in condition or "encomenda" in condition


def _matches_photo_condition(item: Any, requested_condition: str | None) -> bool:
    if requested_condition is None:
        return True
    is_sealed = _is_sealed_catalog_item(item)
    return is_sealed if requested_condition == "sealed" else not is_sealed


def _display_capacity(item: Any) -> str | None:
    capacity = str(getattr(item, "capacity", "") or "").strip()
    if capacity and capacity != "-":
        return capacity
    text = f"{getattr(item, 'name', '')} {getattr(item, 'description', '')}"
    match = re.search(r"\b(\d+(?:[.,]\d+)?\s*(?:GB|TB))\b", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", match.group(1).upper()) if match else None


def _display_condition(item: Any, sealed: bool = False) -> str:
    if sealed or getattr(item, "source", "") == "google_sheets":
        return "novo lacrado"
    return str(getattr(item, "condition", "") or "seminovo").strip().lower()


def _as_public_quantity(value: float | None) -> int | float | None:
    if value is None:
        return None
    number = float(value)
    return int(number) if number.is_integer() else round(number, 2)


def _split_colors(item: Any) -> list[str]:
    raw = getattr(item, "color", None) or getattr(item, "colors", None)
    if isinstance(raw, (list, tuple, set)):
        values = [str(value).strip() for value in raw]
    else:
        values = [part.strip() for part in re.split(r"\s*[|;/]\s*", str(raw or ""))]
    result: list[str] = []
    for value in values:
        if value and value != "-" and value not in result:
            result.append(value)
    return result


class StoreCatalogCache(InventoryCache):
    """Catalog cache with fixed rates, complete availability and API photos."""

    def __init__(self, client: Any, settings: Settings, *args: Any, **kwargs: Any):
        super().__init__(client, settings, *args, **kwargs)
        self._remote_photo_cache: dict[str, list[str]] = {}
        self._remote_photo_lookup_errors: set[str] = set()

    def approved_photo_urls(self) -> set[str]:
        """Return exact HTTPS photo URLs already present in catalog sources."""
        items = [*self.items, *getattr(self.sealed_cache, "items", [])]
        urls = {
            url
            for item in items
            for url in (getattr(item, "photo_urls", []) or [])
            if isinstance(url, str) and url.lower().startswith("https://")
        }
        urls.update(
            url
            for cached_urls in self._remote_photo_cache.values()
            for url in cached_urls
            if isinstance(url, str) and url.lower().startswith("https://")
        )
        return urls

    def _attach_photos(self, item: Any) -> Any:
        # Photo URLs are populated only by Mercado Phone's file endpoint. This
        # method keeps only public HTTPS URLs already attached to the item.
        existing = [
            url
            for url in getattr(item, "photo_urls", [])
            if isinstance(url, str) and url.lower().startswith("https://")
        ]
        urls = list(dict.fromkeys(existing))[:MAX_PRODUCT_PHOTOS]
        if urls == getattr(item, "photo_urls", []):
            return item
        return item.model_copy(update={"photo_urls": urls})

    async def _attach_remote_photos(self, item: Any) -> Any:
        if item is None:
            return None
        item = self._attach_photos(item)
        product_id = str(getattr(item, "external_id", "") or "")
        if getattr(item, "photo_urls", []):
            if product_id:
                self._remote_photo_lookup_errors.discard(product_id)
            return item
        if getattr(item, "source", "") != "mercado_phone" or not _is_device_item(item):
            return item

        if not product_id:
            return item
        if product_id in self._remote_photo_cache:
            urls = self._remote_photo_cache[product_id]
            self._remote_photo_lookup_errors.discard(product_id)
        else:
            try:
                payload = await list_product_files(self.client, product_id, origin=1)
                urls = extract_file_urls(payload)
            except Exception:
                # A photo failure must not break an otherwise valid product
                # answer. Do not cache failures so a later request can retry.
                self._remote_photo_lookup_errors.add(product_id)
                return item
            self._remote_photo_lookup_errors.discard(product_id)
            # An empty response can be transient (the attachment service may
            # lag behind the inventory update). Keep it retryable so a prior
            # catalog lookup cannot suppress a later customer photo request.
            if urls:
                self._remote_photo_cache[product_id] = urls

        return item.model_copy(update={"photo_urls": urls}) if urls else item

    def product_photo_lookup_failed(self, product_id: Any) -> bool:
        return str(product_id or "") in self._remote_photo_lookup_errors

    async def _attach_catalog_photos(self, items: list[Any]) -> list[Any]:
        """Hydrate device photos for the administrative catalog view.

        Customer availability listings intentionally stay cheap and load
        attachments only on demand. The admin catalog explicitly asks for
        photo counts, so fetch only available device rows with bounded
        concurrency while preserving the original item order.
        """
        semaphore = asyncio.Semaphore(8)

        async def attach(item: Any) -> Any:
            if not _is_device_item(item) or not _is_available_item(item):
                return item
            async with semaphore:
                return await self._attach_remote_photos(item)

        return list(await asyncio.gather(*(attach(item) for item in items)))

    async def search(self, query: str, limit: int = 5):
        accessory_query = _is_accessory_catalog_query(query)
        if _is_excluded_query(query) and not accessory_query:
            return []
        # Fetch enough candidates before re-ranking so an exact base model is
        # not discarded by a close Pro/Max variant. Unavailable Mercado Phone
        # states are removed before every customer-facing search path.
        inventory_items = await super().search(query, limit=max(limit, 300))
        if (
            _requested_iphone_model_floor(query) is not None
            or _closed_iphone_model_range(_normalize(query)) is not None
        ):
            # InventoryCache.search_inventory prefilters on literal query
            # tokens. A plural request such as "iPhones 13 pra cima" can
            # otherwise drop every generation except the one whose number is
            # written in the query before the range matcher runs.
            seen_inventory_ids = {str(getattr(item, "external_id", "")) for item in inventory_items}
            inventory_items.extend(
                item
                for item in self.items
                if str(getattr(item, "external_id", "")) not in seen_inventory_ids
            )
        candidates = [
            item
            for item in inventory_items
            if (_is_device_item(item) or (accessory_query and _is_sealed_accessory_item(item)))
            and (getattr(item, "source", "") != "mercado_phone" or _is_available_item(item))
        ]
        candidates = [item for item in candidates if _matches_requested_model(query, item)]
        requested_condition = _requested_availability_condition(query)
        candidates = [
            item
            for item in candidates
            if _matches_photo_condition(item, requested_condition)
        ]

        ranked = sorted(
            candidates,
            key=lambda item: (_catalog_score(query, item), item.name, item.capacity or ""),
            reverse=True,
        )
        selected = [item for item in ranked if _catalog_score(query, item) > 0][:limit]
        return [await self._attach_remote_photos(item) for item in selected]


    async def find_product_photos(self, query: str) -> Any | None:
        """Find one exact in-stock Mercado Phone item for a photo request.

        Photo lookup must not choose a neighboring model just because it has
        attachments. Model, storage, availability, condition, and any explicit
        color are resolved before the selected item's attachments are loaded.
        """
        if _is_excluded_query(query):
            return None

        requested_condition = _requested_photo_condition(query)
        candidates = [
            item
            for item in await super().search(query, limit=300)
            if getattr(item, "source", "") == "mercado_phone"
            and _is_device_item(item)
            and _is_available_item(item)
            and _matches_photo_condition(item, requested_condition)
        ]
        candidates = [item for item in candidates if _matches_requested_family(query, item)]
        if not candidates:
            return None

        target_model = _model_key(query)
        if target_model is not None:
            exact_model_candidates = [
                item for item in candidates if _model_key(item.name) == target_model
            ]
            if exact_model_candidates:
                candidates = exact_model_candidates
            elif not target_model[1]:
                normalized_query = _score_text(query)
                related_model_candidates = [
                    item
                    for item in candidates
                    if (_model_key(item.name) or (None, ""))[0] == target_model[0]
                ]
                mentioned_colors = {
                    _score_text(getattr(item, "color", None) or getattr(item, "colors", None))
                    for item in related_model_candidates
                    if _score_text(getattr(item, "color", None) or getattr(item, "colors", None))
                    and re.search(
                        rf"(?<!\w){re.escape(_score_text(getattr(item, 'color', None) or getattr(item, 'colors', None)))}(?!\w)",
                        normalized_query,
                    )
                }
                if len(mentioned_colors) == 1:
                    candidates = related_model_candidates
                else:
                    return None
            else:
                return None

        current_photo_color = re.search(
            r"(?im)^\s*foto_cor_atual\s*:",
            str(query or ""),
        )
        target_capacity = _explicit_capacity_hint(query)
        if target_capacity is None and current_photo_color is None:
            # A color-only follow-up selects a unit from the previous product
            # list. Do not let that list's first capacity override the color;
            # an explicitly selected current capacity still uses the hint above.
            target_capacity = _capacity_key(query)
        if target_capacity is not None:
            candidates = [
                item
                for item in candidates
                if _capacity_key(getattr(item, "capacity", None) or getattr(item, "name", ""))
                == target_capacity
            ]
            if not candidates:
                return None

        scored = [(_catalog_score(query, item, match_price=True), item) for item in candidates]
        best_score = max(score for score, _item in scored)
        if best_score <= 0:
            return None

        top = [item for score, item in scored if score == best_score]
        unique_top = {str(getattr(item, "external_id", "")): item for item in top}
        if len(unique_top) > 1:
            # An ambiguous request must never expose a different customer's
            # product photos. Ask for a detail instead of guessing.
            return None
        return await self._attach_remote_photos(next(iter(unique_top.values())))

    async def get_catalog_reference(self, product_id: str):
        item = next(
            (item for item in self.items if item.external_id == product_id), None
        ) if self.ready else None
        if item is None:
            item = await self.client.fetch_inventory_item(product_id)
        if item is None or not _is_device_item(item) or not _is_available_item(item):
            return None
        return item

    async def get(self, product_id: str):
        item = await super().get(product_id)
        if item is None or not _is_device_item(item):
            return None
        if getattr(item, "source", "") == "mercado_phone" and not _is_available_item(item):
            return None
        return await self._attach_remote_photos(item)

    @staticmethod
    def _individualize(
        items: list[Any], *, sealed: bool, preserve_iphone_order: bool = False
    ) -> list[dict[str, Any]]:
        """Expose one entry per catalog row instead of merging equal models."""
        entries: list[dict[str, Any]] = []
        for item in items:
            if not _is_device_item(item):
                continue
            if not sealed and not _is_available_item(item):
                continue
            name = str(getattr(item, "name", "") or "").strip()
            capacity = _display_capacity(item)
            colors = _split_colors(item)
            price = getattr(item, "price_brl", None)
            entries.append(
                {
                    "nome": name,
                    "capacidade": capacity,
                    "condicao": _display_condition(item, sealed=sealed),
                    "quantidade": None if sealed else _as_public_quantity(getattr(item, "quantity", None)),
                    "precos_brl": [round(float(price), 2)] if price is not None else [],
                    "cores": colors,
                    "cor": getattr(item, "color", None) or (colors[0] if len(colors) == 1 else None),
                    "saude_bateria": getattr(item, "battery_health", None),
                    "fotos_disponiveis": min(MAX_PRODUCT_PHOTOS, len(getattr(item, "photo_urls", []) or [])),
                }
            )
        sorted_entries = sorted(
            entries,
            key=lambda entry: (
                product_model_sort_key(entry.get("nome")),
                capacity_sort_key(entry.get("capacidade")),
                str(entry.get("cor") or "").lower(),
                str(entry.get("condicao") or "").lower(),
            ),
        )

        if preserve_iphone_order:
            def is_iphone(entry: dict[str, Any]) -> bool:
                return bool(re.match(r"^iphone\b", entry["nome"], flags=re.IGNORECASE))

            # Keep accessory positions and order, replacing only iPhone slots.
            sheet_iphones = iter(entry for entry in entries if is_iphone(entry))
            return [next(sheet_iphones) if is_iphone(entry) else entry for entry in sorted_entries]
        return sorted_entries

    async def _refresh_catalog_sources(self) -> list[Any]:
        await self.ensure_fresh()
        sealed_items: list[Any] = []
        if self.sealed_cache is not None:
            ensure_fresh = getattr(self.sealed_cache, "ensure_fresh", None)
            if callable(ensure_fresh):
                try:
                    await ensure_fresh()
                except Exception:
                    # A cached BOT snapshot can still be used; its source is
                    # explicitly marked as by-order rather than in-stock.
                    pass
            sealed_items = [self._attach_photos(item) for item in getattr(self.sealed_cache, "items", [])]

        return sealed_items

    async def available_device_items(self) -> list[Any]:
        """Keep row identifiers for generation quotes without a ranked search limit."""
        sealed_items = await self._refresh_catalog_sources()
        return [
            item for item in self.items if _is_device_item(item) and _is_available_item(item)
        ] + [item for item in sealed_items if _is_device_item(item)]

    async def list_available_products(
        self, *, include_photos: bool = False, preserve_sealed_iphone_order: bool = False
    ) -> dict[str, Any]:
        sealed_items = await self._refresh_catalog_sources()
        # Do not request every attachment for the customer-facing list.
        # The administrative catalog opts in to photo hydration because it
        # displays the number of available attachments for each device.
        # Mercado Phone can also contain new sealed units that are physically
        # in stock; keep them apart from both used devices and sheet-only
        # made-to-order prices.
        seminovo_items = [item for item in self.items if not _is_sealed_catalog_item(item)]
        ready_sealed_items = [item for item in self.items if _is_sealed_catalog_item(item)]
        if include_photos:
            seminovo_items = await self._attach_catalog_photos(seminovo_items)
            ready_sealed_items = await self._attach_catalog_photos(ready_sealed_items)
        seminovos = self._individualize(seminovo_items, sealed=False)
        lacrados_pronta_entrega = self._individualize(ready_sealed_items, sealed=False)
        lacrados = self._individualize(
            sealed_items, sealed=True, preserve_iphone_order=preserve_sealed_iphone_order
        )
        return {
            "encontrado": bool(seminovos or lacrados_pronta_entrega or lacrados),
            "seminovos": seminovos,
            "lacrados_pronta_entrega": lacrados_pronta_entrega,
            "lacrados": lacrados,
            "total_modelos": len(seminovos) + len(lacrados_pronta_entrega) + len(lacrados),
        }

    async def _select_priced_candidate(self, query: str) -> tuple[Any | None, dict[str, Any] | None]:
        condition_override_match = _INSTALLMENT_CONDITION_OVERRIDE_RE.search(query or "")
        condition_override = (
            condition_override_match.group(1) if condition_override_match else None
        )
        candidate_query = _INSTALLMENT_CONDITION_OVERRIDE_RE.sub(" ", query or "")
        color_pattern = r"(?im)^__installment_color__:\s*([^\n]+)"
        color_match = re.search(color_pattern, candidate_query)
        candidate_query = re.sub(color_pattern, "", candidate_query)
        candidate_query = re.sub(
            r"\b(?:acompanha\w*|inclui\w*)\b(?:\s+\w+){0,8}\s+nov[oa]s?\b",
            " ",
            candidate_query,
            flags=re.IGNORECASE,
        )
        candidate_query = re.sub(
            r"\b(?:com\s+)?(?:cabos?|fontes?|carregador(?:es)?|acessorios?)\b"
            r"(?:\s+\w+){0,3}\s+nov[oa]s?\b",
            " ",
            candidate_query,
            flags=re.IGNORECASE,
        ).strip()
        search_limit = 10
        results = await self.search(candidate_query, limit=search_limit)
        candidates = [item for item in results if item.price_brl is not None]
        if condition_override:
            candidates = [
                item
                for item in candidates
                if (
                    _is_sealed_catalog_item(item)
                    if condition_override == "sealed"
                    else not _is_sealed_catalog_item(item)
                )
            ]
            if color_match:
                requested_color = _catalog_color_key(color_match[1])
                candidates = [
                    item
                    for item in candidates
                    if any(
                        re.search(
                            rf"(?<!\w){re.escape(requested_color)}(?!\w)",
                            _catalog_color_key(color),
                        )
                        for color in _split_colors(item)
                    )
                ]
            if not candidates:
                condition_label = "seminovo" if condition_override == "used" else "novo lacrado"
                return None, {
                    "encontrado": False,
                    "motivo": f"Produto {condition_label} com preço confirmado não localizado",
                    "condicao_solicitada": condition_override,
                }

        requested_capacity = _explicit_capacity_hint(candidate_query)
        if requested_capacity:
            candidates = [
                item
                for item in candidates
                if _capacity_key(getattr(item, "capacity", None) or getattr(item, "name", ""))
                == requested_capacity
            ]
        requested_battery = _requested_battery_health(candidate_query)
        if requested_battery is not None:
            battery_candidates = [
                item
                for item in candidates
                if _battery_key(getattr(item, "battery_health", None)) == requested_battery
            ]
            # A single capacity named in the current turn outranks a battery
            # value inherited from a previous multi-unit availability list.
            if battery_candidates or not requested_capacity:
                candidates = battery_candidates
        if not candidates:
            if condition_override:
                condition_label = "seminovo" if condition_override == "used" else "novo lacrado"
                return None, {
                    "encontrado": False,
                    "motivo": f"Produto {condition_label} solicitado com preço confirmado não localizado",
                    "condicao_solicitada": condition_override,
                }
            if requested_battery is not None:
                return None, {
                    "encontrado": False,
                    "motivo": f"Unidade com saude da bateria de {requested_battery:g}% e preco confirmado nao localizada",
                }
            return None, {"encontrado": False, "motivo": "Produto com preço confirmado não localizado"}

        condition_pair = False
        if len(candidates) == 2 and not _requested_condition_occurrences(candidate_query):
            condition_keys = {
                "sealed"
                if _is_sealed_catalog_item(item)
                else _requested_photo_condition(getattr(item, "condition", "")) or "unknown"
                for item in candidates
            }
            product_keys = {
                (
                    _model_key(item.name),
                    _capacity_key(getattr(item, "capacity", None) or item.name),
                )
                for item in candidates
            }
            condition_pair = (
                condition_keys == {"used", "sealed"}
                and len(product_keys) == 1
                and next(iter(product_keys))[0] is not None
                and next(iter(product_keys))[1] is not None
            )

        requested_price_cents = _requested_catalog_price_cents(candidate_query)
        price_selects_one_candidate = requested_price_cents is not None and sum(
            round(float(item.price_brl) * 100) == requested_price_cents
            for item in candidates
        ) == 1
        condition_pair = condition_pair and not price_selects_one_candidate

        scored = [
            (_catalog_score(candidate_query, item, match_price=True), item)
            for item in candidates
        ]
        best_score = max(score for score, _item in scored)
        best_candidates = [item for score, item in scored if score == best_score]
        unique_best = {
            str(getattr(item, "external_id", "")): item for item in best_candidates
        }

        # Installments depend on price, not the physical unit. Compare the
        # entire result before truncating ambiguous options for display.
        if len(unique_best) > 1 and len(results) < search_limit and len({
            (item.name, item.capacity, item.condition, item.source, item.price_brl)
            for item in candidates
        }) == 1:
            return best_candidates[0], None

        if condition_pair or len(unique_best) > 1:
            return None, {
                "encontrado": False,
                "ambiguo": True,
                "candidatos": [
                    {
                        "referencia": item.external_id,
                        "nome": item.name,
                        "capacidade": item.capacity,
                        "condicao": _display_condition(
                            item,
                            sealed=_is_sealed_catalog_item(item),
                        ),
                        "cor": getattr(item, "color", None) or getattr(item, "colors", None),
                        "preco_brl": item.price_brl,
                        "saude_bateria": getattr(item, "battery_health", None),
                    }
                    for item in candidates[:3]
                ],
            }
        return next(iter(unique_best.values())), None

    @staticmethod
    def _add_price_source(result: dict[str, Any], item: Any) -> dict[str, Any]:
        result["condicao"] = item.condition
        result["fonte_preco"] = (
            "planilha BOT - novo lacrado"
            if item.source == "google_sheets"
            else "catálogo Mercado Phone"
        )
        return result

    async def simulate_installment(self, query: str, installments: int) -> dict[str, Any]:
        item, error = await self._select_priced_candidate(query)
        if error:
            return error
        result = simulate_installment(item, int(installments))
        return self._add_price_source(result, item)

    async def simulate_all_installments(self, query: str) -> dict[str, Any]:
        item, error = await self._select_priced_candidate(query)
        if error:
            return error
        result = simulate_installment_table(item)
        return self._add_price_source(result, item)

    async def simulate_installment_with_entry(
        self,
        query: str,
        entry_amount_brl: float,
        installments: int,
    ) -> dict[str, Any]:
        item, error = await self._select_priced_candidate(query)
        if error:
            return error
        result = simulate_installment_with_entry(item, entry_amount_brl, int(installments))
        return self._add_price_source(result, item)

    async def simulate_all_installments_with_entry(
        self,
        query: str,
        entry_amount_brl: float,
    ) -> dict[str, Any]:
        item, error = await self._select_priced_candidate(query)
        if error:
            return error
        result = simulate_installment_table_with_entry(item, entry_amount_brl)
        return self._add_price_source(result, item)

    async def simulate_all_installments_with_percentage_entry(
        self, query: str, percentage: float | Fraction
    ) -> dict[str, Any]:
        item, error = await self._select_priced_candidate(query)
        if error:
            return error
        share = Fraction(str(percentage)) / 100
        entry = (Decimal(str(item.price_brl)) * share.numerator / share.denominator).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        result = simulate_installment_table_with_entry(item, float(entry))
        return self._add_price_source(result, item)

    async def simulate_all_installments_with_half_entry(self, query: str) -> dict[str, Any]:
        item, error = await self._select_priced_candidate(query)
        if error:
            return error
        entry = round(item.price_brl / 2, 2)
        result = simulate_installment_table_with_entry(item, entry)
        return self._add_price_source(result, item)


"""Shared normalization and greetings."""

import re
import unicodedata


def _normalize(value: str) -> str:
    # Keep the Portuguese copula in phrases such as "15 é original" from
    # becoming the model alias "15 e" during accent removal.
    value = re.sub(r"(?<=\d)\s+é\b", " __copula__ ", value or "", flags=re.IGNORECASE)
    without_accents = "".join(
        char for char in unicodedata.normalize("NFKD", value) if not unicodedata.combining(char)
    )
    normalized = re.sub(r"\s+", " ", without_accents).strip().lower()
    normalized = re.sub(r"(?<=\d)(?=[a-z])", " ", normalized)
    return re.sub(r"\bpromax\b", "pro max", normalized)


def standalone_greeting(text: str) -> str | None:
    """Return the salutation when the message contains only a greeting."""
    greeting = re.fullmatch(
        r"(?:(oi+|ola)[!.,? ]*)?(bom dia|boa tarde|boa noite)?"
        r"(?:[!.,? ]+(?:meu amigo|minha amiga))?"
        r"(?:[!.,? ]*(?:tudo|td) bem)?[!.,? ]*",
        _normalize(text),
    )
    if greeting and (greeting[1] or greeting[2]):
        return greeting[2] or ("olá" if greeting[1] == "ola" else "oi")
    return None

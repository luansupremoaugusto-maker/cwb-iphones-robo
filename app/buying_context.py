"""Rebuild a customer's short-lived buying context from their persisted conversation."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.adapters.catalog_cache import _catalog_families, _requested_iphone_model_keys
from app.agent_rules.text import _normalize
from app.trade_in import is_trade_in_request


@dataclass(frozen=True)
class BuyingContext:
    offers: tuple[str, ...] = ()
    entry: float | None = None
    budget: float | None = None
    ready_only: bool = False
    photos_sent: bool = False


def leaves_iphone_catalog(text: str) -> bool:
    return any(family != "iphone" for family in _catalog_families(text))


def buying_context(history: list[dict[str, str]] | None) -> BuyingContext:
    """No shared mutable state. Prices, stock and URLs never survive a turn."""
    from app.agent import (
        _extract_budget_limit,
        _extract_entry_amount,
        _extract_installment_budget,
        _is_pronta_entrega_only_request,
    )

    offers = ()
    entry = budget = None
    ready_only = photos_sent = False
    for message in (history or [])[-12:]:
        content = message.get("content", "")
        normalized = _normalize(content)
        if leaves_iphone_catalog(content):
            offers = ()
            entry = budget = None
            ready_only = photos_sent = False
            continue
        if message.get("role") == "user":
            if is_trade_in_request(content) or re.search(
                r"\b(?:esquece|desisti|nao quero mais|outro modelo|mudei de ideia|ja comprei)\b",
                normalized,
            ):
                offers = ()
                entry = budget = None
                ready_only = photos_sent = False
            models = _requested_iphone_model_keys(content)
            # A partial selection must never renumber the original list.
            if (
                models
                and offers
                and not any(_requested_iphone_model_keys(label) == models for label in offers)
            ):
                offers = ()
                entry = budget = None
                ready_only = photos_sent = False
            if re.search(
                r"\b(?:sem entrada|sem dar entrada|sem sinal|nao vou dar entrada)\b", normalized
            ):
                entry = None
            elif (amount := _extract_entry_amount(content)) is not None:
                entry = amount
            if "sem limite" in normalized:
                budget = None
            elif (
                not _extract_installment_budget(content)
                and (limit := _extract_budget_limit(content)) is not None
            ):
                budget = limit
            if re.search(
                r"\b(?:pode ser por encomenda|aceito encomenda|nao precisa ser pronta entrega)\b",
                normalized,
            ):
                ready_only = False
            elif _is_pronta_entrega_only_request(content) or re.search(
                r"\b(?:nao quero|sem|nada de|nao aceito) (?:por )?encomenda\b", normalized
            ):
                ready_only = True
        elif message.get("role") == "assistant":
            if normalized.strip(" .") in {"foto enviada", "fotos enviadas", "imagem enviada"}:
                photos_sent = True
            if "R$" not in content:
                continue
            rows = []
            for line in content.splitlines():
                if "R$" not in line:
                    if line.lstrip().startswith("•"):
                        rows = []
                        break
                    continue
                label = line.split("R$", 1)[0].strip(" •*-—")
                if not (
                    re.match(r"^iphone\s", label, re.I)
                    and len(_requested_iphone_model_keys(label)) == 1
                    and len(label.split(" — ")) == 4
                    and len(label) <= 120
                    and re.fullmatch(r"[\w .,|()—–/-]+", label)
                ):
                    rows = []
                    break
                rows.append(label)
            offers = tuple(rows) if len(rows) <= 12 else ()
            photos_sent = False
    return BuyingContext(offers, entry, budget, ready_only, photos_sent)

"""Buyer intent and negotiation in a catalog conversation."""

from __future__ import annotations

import re

from app.agent_rules.text import _normalize
from app.trade_in import (
    is_box_inclusion_question,
    is_catalog_purchase_advice_request,
    is_trade_in_context_request,
    trade_in_em_andamento,
)

_CATALOG_CONTEXT_ACKNOWLEDGEMENT_RE = re.compile(
    r"^(?:(?:muito\s+)?obrigad[oa]s?|valeu|agradeco|perfeito|beleza|blz|show|"
    r"certo|ok|imagina|de nada|por nada)(?:\s+(?:amigo|amiga))?[.!?,\s]*$",
    re.IGNORECASE,
)


def _has_recent_catalog_product_context(
    history: list[dict[str, str]] | None,
    *,
    skip_acknowledgements: bool = False,
) -> bool:
    import app.agent as rules

    for entry in reversed(history or []):
        if entry.get("role") == "user":
            if skip_acknowledgements and _CATALOG_CONTEXT_ACKNOWLEDGEMENT_RE.fullmatch(
                _normalize(entry.get("content", ""))
            ):
                continue
            break
        if entry.get("role") != "assistant" or not entry.get("content"):
            continue
        answer = _normalize(entry.get("content", ""))
        if answer in {"imagem enviada", "foto enviada", "fotos enviadas"}:
            continue
        if rules._has_product_reference(answer) and any(
            marker in answer
            for marker in (
                "r$",
                "bateria",
                "disponivel",
                "disponibilidade",
                "capacidade",
                "gb",
                "seminovo",
                "lacrado",
            )
        ):
            return True
    return False


def _is_catalog_purchase_advice_question(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    if not is_catalog_purchase_advice_request(text):
        return False
    if not history or trade_in_em_andamento(history):
        return False
    if is_trade_in_context_request(text, history):
        return False
    return _has_recent_catalog_product_context(history)


_CATALOG_PRICE_NEGOTIATION_AMOUNT_RE = re.compile(
    r"(?:\br\$\s*(?:\d{1,3}(?:[.,]\d{3})+|\d{3,5})(?:[.,]\d{1,2})?(?!\w)"
    r"|(?:\d{1,3}(?:[.,]\d{3})+|\d{3,5})(?:[.,]\d{1,2})?\s*"
    r"(?:\$|reais?|conto|mil|k)(?!\w))",
    re.IGNORECASE,
)
_CATALOG_PRICE_NEGOTIATION_VERB_RE = re.compile(
    r"\b(?:consegue|conseguem|faz|fazer|melhor(?:ar)?|negociar|negociacao)\b",
    re.IGNORECASE,
)
_CATALOG_PRICE_DISCOUNT_RE = re.compile(
    r"\b(?:descont\w*|abatimento|promoc\w*)\b"
    r"|\b(?:preco|valor)\s+(?:mais\s+)?melhor\b"
    r"|\bmelhor\s+(?:preco|valor)\b",
    re.IGNORECASE,
)


def _has_recent_catalog_sale_context(history: list[dict[str, str]] | None) -> bool:
    import app.agent as rules

    for entry in reversed((history or [])[-8:]):
        if entry.get("role") != "assistant" or not entry.get("content"):
            continue
        answer = _normalize(entry.get("content", ""))
        if re.search(
            r"\b(?:favor preencher lista de avaliacao|parte do pagamento|como entrada|"
            r"para troca|na troca|compramos produtos|mediante avaliacao)\b",
            answer,
        ):
            return False
        return bool(
            rules._has_product_reference(answer)
            and any(
                marker in answer
                for marker in (
                    "r$",
                    "bateria",
                    "disponivel",
                    "disponibilidade",
                    "capacidade",
                    "gb",
                    "seminovo",
                    "lacrado",
                )
            )
        )
    return False


_CATALOG_BUDGET_OBJECTION_RE = re.compile(
    r"\b(?:fora\s+do\s+(?:meu\s+)?orcamento|"
    r"acima\s+do\s+(?:meu\s+)?orcamento|"
    r"nao\s+(?:cabe|entra)\s+no\s+(?:meu\s+)?orcamento)\b",
    re.IGNORECASE,
)
_CATALOG_ACKNOWLEDGEMENT_RE = re.compile(
    r"(?:mas\s+)?(?:obrigad[oa]|valeu|agradeco)(?:\s+(?:amigo|amiga))?[.!?,\s]*"
)


def _has_recent_catalog_offer(
    history: list[dict[str, str]] | None,
    current_text: str | None = None,
) -> bool:
    import app.agent as rules

    entries = list(history or [])
    if (
        entries
        and entries[-1].get("role") == "user"
        and _normalize(entries[-1].get("content", "")) == _normalize(current_text)
    ):
        entries.pop()

    customer_messages_after_offer = 0
    for entry in reversed(entries[-8:]):
        role = entry.get("role")
        content = entry.get("content", "")
        if role == "user":
            customer_messages_after_offer += 1
            if customer_messages_after_offer > 1:
                return False
            continue
        if role != "assistant" or not content:
            continue
        answer = _normalize(content)
        if re.search(
            r"\b(?:lista de avaliacao|parte do pagamento|como entrada|"
            r"para troca|na troca|compramos produtos|mediante avaliacao)\b",
            answer,
        ):
            return False
        if rules._has_product_reference(answer) and re.search(r"\br\s*\$\s*[\d.]", answer):
            return True
    return False


def _is_catalog_budget_objection(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    normalized = _normalize(text)
    if re.search(
        r"\b(?:tem|teria|mostra|mostrar|manda|mandar|envia|enviar|"
        r"quero|queria|preciso|consegue|conseguem|faz|fazer|qual|quais|"
        r"quanto|custa|aceita|pix|cartao|parcel\w*|foto|cor|estoque|disponivel)\b",
        normalized,
    ):
        return False
    if _CATALOG_BUDGET_OBJECTION_RE.search(normalized):
        objection = normalized
    elif _CATALOG_ACKNOWLEDGEMENT_RE.fullmatch(normalized):
        objection = next(
            (
                _normalize(entry.get("content", ""))
                for entry in reversed(history or [])
                if entry.get("role") == "user" and _normalize(entry.get("content", "")) != normalized
            ),
            "",
        )
    else:
        return False
    return bool(
        _CATALOG_BUDGET_OBJECTION_RE.search(objection) and _has_recent_catalog_offer(history, text)
    )


_CATALOG_ALTERNATIVE_SEARCH_ACK_RE = re.compile(
    r"^(?:sim|ok|okay|certo|perfeito|beleza|blz|show|pode|pode\s+sim|"
    r"pode\s+ser|claro|ta\s+bom|esta\s+bem)(?:\s+(?:amigo|amiga))?[.!?,\s]*$",
    re.IGNORECASE,
)


def _is_short_confirmation_of_catalog_alternative_offer(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    if not _CATALOG_ALTERNATIVE_SEARCH_ACK_RE.fullmatch(_normalize(text or "")):
        return False

    entries = list(history or [])
    if (
        entries
        and entries[-1].get("role") == "user"
        and _normalize(entries[-1].get("content", "")) == _normalize(text or "")
    ):
        entries.pop()
    if not entries or entries[-1].get("role") != "assistant":
        return False

    previous_reply = _normalize(entries[-1].get("content", ""))
    offers_higher_range = bool(re.search(r"\bfaixa(?:\s+de\s+preco)?\s+maior\b", previous_reply))
    offers_another_model = bool(re.search(r"\boutro\s+modelo\b", previous_reply))
    offers_a_search = bool(re.search(r"\b(?:procurar|buscar|consultar|verificar)\b", previous_reply))
    return offers_higher_range and offers_another_model and offers_a_search


def _is_catalog_delivery_timing_decline(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    import app.agent as rules

    normalized = _normalize(text)
    if not normalized or "?" in (text or ""):
        return False

    ready_stock_decline = re.fullmatch(
        r"(?:entendi[\s,.!]+)?(?:pior\s+que\s+)?"
        r"preciso\s+(?:que\s+seja\s+)?(?:a\s+)?pronta\s+entrega(?:\s+mesmo)?[\s,.!]+"
        r"nao\s+(?:da\s+(?:pra|para)|posso|consigo)\s+esperar"
        r"(?:[\s,.!]+(?:muit[oa]\s+)?obrigad[oa](?:\s+mesmo\s+assim)?)?[\s,.!]*",
        normalized,
    )
    if not ready_stock_decline and (
        not re.search(
            r"\b(?:por\s+encomenda\s+)?(?:nao\s+)?(?:vai\s+)?"
            r"(?:chega(?:r)?\s+a\s+tempo|dar\s+tempo)\b",
            normalized,
        )
        or re.search(
            r"\b(?:tem|teria|mostra|mostrar|manda|mandar|envia|enviar|"
            r"quero|queria|preciso|qual|quais|quanto|custa|preco|"
            r"disponivel|estoque|outra\s+opcao|outro\s+modelo)\b",
            normalized,
        )
    ):
        return False

    for entry in reversed((history or [])[-10:]):
        if entry.get("role") != "assistant" or not entry.get("content"):
            continue
        answer = _normalize(entry["content"])
        if rules._has_product_reference(answer) and re.search(r"\bpor\s+encomenda\b", answer):
            return True
    return False


def _is_catalog_price_negotiation(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    """Recognize a buyer negotiating a price already quoted by the store."""
    import app.agent as rules

    normalized = _normalize(text)
    if not normalized or not history:
        return False
    if trade_in_em_andamento(history) or is_trade_in_context_request(normalized, history):
        return False
    if rules._is_cash_discount_question(normalized):
        return False
    if re.search(r"\b(?:entrada|sinal|parcel\w*|parcelamento|restante)\b", normalized):
        return False
    if not _has_recent_catalog_sale_context(history):
        return False

    has_discount_request = bool(_CATALOG_PRICE_DISCOUNT_RE.search(normalized))
    has_target_amount = bool(_CATALOG_PRICE_NEGOTIATION_AMOUNT_RE.search(normalized)) or bool(
        re.search(
            r"\b(?:faz|fazer|sair|sai|fica|ficar)\s+por\s+(?:r\$\s*)?"
            r"(?:\d{1,3}(?:[.,]\d{3})+|\d{3,5})(?:[.,]\d{1,2})?\b",
            normalized,
        )
    )
    if not has_discount_request and not has_target_amount:
        return False
    return has_discount_request or bool(_CATALOG_PRICE_NEGOTIATION_VERB_RE.search(normalized))


def _is_catalog_buyer_details_question(
    text: str | None,
    history: list[dict[str, str]] | None = None,
) -> bool:
    """Recognize a buyer checking the condition of an advertised device."""
    import app.agent as rules

    normalized = _normalize(text)
    if not normalized:
        return False

    # A generic payment follow-up after a catalog offer is not a device-state question.
    has_device_detail = bool(
        re.search(
            r"\b(?:bateria|tela|display|vidro|pecas?|face\s+id|c[aâ]meras?|"
            r"alto\s+falante|microfone|carregamento|botoes?|trocad\w*|"
            r"substituid\w*|problema\w*|manuten\w*|bloqueio|icloud|"
            r"restric\w*|condic\w*|estado)\b",
            normalized,
        )
    )
    if rules._is_payment_methods_question(text) and not has_device_detail:
        return False

    has_catalog_context = _has_recent_catalog_product_context(history)
    buyer_context = re.search(
        r"\b(?:interesse\s+em\s+compr\w*|antes\s+de\s+fechar|"
        r"(?:quero|vou|pretendo|gostaria\s+de)\s+compr\w*)\b",
        normalized,
    )
    state_question = re.search(
        r"\b(?:foi|foram|teve|tiveram|funcion\w*|"
        r"problema\w*|manuten\w*|trocad\w*|substituid\w*|bloqueio|"
        r"icloud|restric\w*)\b",
        normalized,
    )
    named_product_state_question = bool(
        rules._has_product_reference(normalized)
        and re.search(r"\b(?:tem|possui|esta|e|vem)\b", normalized)
        and re.search(r"\b(?:bateria|tela|display|vidro|pecas?)\b", normalized)
        and re.search(r"\b(?:trocad\w*|substituid\w*)\b", normalized)
    )
    box_inclusion_question = bool(
        rules._has_product_reference(normalized) and is_box_inclusion_question(normalized)
    )
    if (
        not buyer_context
        and not (has_catalog_context and state_question)
        and not named_product_state_question
        and not box_inclusion_question
    ):
        return False

    if box_inclusion_question:
        return True

    detail_groups = (
        re.search(r"\b(?:bateria|tela|display|vidro|pecas?)\b", normalized),
        re.search(
            r"\b(?:face\s+id|c[aâ]meras?|alto\s+falante|microfone|"
            r"carregamento|botoes?|funcion\w*)\b",
            normalized,
        ),
        re.search(
            r"\b(?:ja\s+foi|trocad\w*|substituid\w*|problema\w*|manuten\w*)\b",
            normalized,
        ),
        re.search(r"\b(?:bloqueio|icloud|restric\w*)\b", normalized),
    )
    return sum(bool(group) for group in detail_groups) >= 2 or bool(
        has_catalog_context and state_question and any(detail_groups)
    )


_SEMINOVO_PRICE_CONFIRMATION_RE = re.compile(
    r"^(?:no\s+valor(?:\s+de)?|por)\s+(?:r\$\s*)?\d[\d.,]*\s+"
    r"(?:__copula__|e)\s+(?:um\s+)?(?:semi[\s-]+nov[oa]|usad[oa])"
    r"(?:\s+entao)?(?:[,;]?\s+(?:sem\s+problema|ok|tudo\s+bem|"
    r"certo|correto|perfeito))*$",
    re.IGNORECASE,
)


def _known_seminovo_price_confirmation_query(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> str | None:
    """Return the latest specific seminovo offer for a price confirmation."""
    import app.agent as rules

    normalized = _normalize(text or "").strip(" .!?\t\r\n")
    if not normalized or not history or not _SEMINOVO_PRICE_CONFIRMATION_RE.fullmatch(normalized):
        return None
    if trade_in_em_andamento(history) or is_trade_in_context_request(text, history):
        return None

    latest_assistant = next(
        (
            entry.get("content", "")
            for entry in reversed(history)
            if entry.get("role") == "assistant" and entry.get("content", "").strip()
        ),
        "",
    )
    if not latest_assistant or history[-1].get("role") != "assistant":
        return None

    for sentence in re.split(r"(?<=[.!?])\s+|\r?\n", latest_assistant):
        normalized_sentence = _normalize(sentence)
        if (
            rules._has_product_reference(normalized_sentence)
            and rules._has_seminovo_reference(normalized_sentence)
            and re.search(
                r"\b(?:disponivel|estoque|consta|encontrei|temos|r\$)\b",
                normalized_sentence,
            )
        ):
            return re.sub(
                r"\b(?:seminov[oa]s?|semi[\s-]+nov[oa]s?|usad[oa]s?)\b.*$",
                "",
                normalized_sentence,
            ).strip()
    return None


def _catalog_offer_model_markers(query: str) -> tuple[str, ...]:
    """Extract non-iPhone model markers needed to distinguish catalog variants."""
    normalized = _normalize(query)
    family_match = re.search(
        r"\b(?:ipad|macbook|airpods?|apple\s+watch)\b",
        normalized,
    )
    if family_match is None:
        return ()

    product_name = re.split(
        r"\b(?:seminov[oa]s?|semi[\s-]+nov[oa]s?|usad[oa]s?|"
        r"lacrad\w*|nov\w*|disponivel|estoque|r\$|bateria)\b",
        normalized[family_match.end() :],
        maxsplit=1,
    )[0]
    return tuple(
        dict.fromkeys(
            re.findall(
                r"\b(?:pro|max|mini|plus|air|se|ultra|m\d{1,2}|"
                r"a\d{1,2}|\d{1,2})\b",
                product_name,
            )
        )
    )

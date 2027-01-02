"""Store response handlers for AgentService."""

from __future__ import annotations

import re
from datetime import timedelta

from app.agent_rules.store import (
    _declines_visit_day,
    _is_tomorrow_store_status_request,
    _requests_first_visit_slot,
    OFFICE_RETURN,
    _office_recess,
    _recess_reply,
    _special_closure_for_store_request,
    _special_closure_reply,
    _store_now,
    _visit_positive_clauses,
    _VISIT_DATE_CORRECTION_RE,
)

from app.agent import (
    AgentDecision,
    CONDITION_HANDOFF_REASON,
    DELIVERY_FEE_HANDOFF_REASON,
    DELIVERY_FEE_HANDOFF_REPLY,
    _appointment_context,
    _customer_product_request_context_query,
    _CATALOG_CONTEXT_ACKNOWLEDGEMENT_RE,
    _delivery_or_pickup_reply,
    _delivery_payment_reply,
    _has_explicit_sealed_condition,
    _has_delivery_context,
    _has_product_reference,
    _has_sealed_reference,
    _has_seminovo_reference,
    _has_unanswered_reservation_request,
    _has_visit_date_reference,
    _installment_context_query,
    _is_appointment_followup,
    _is_accessory_inclusion_question,
    _is_business_weekday,
    _is_current_date_request,
    _is_delivery_fee_request,
    _is_delivery_followup_request,
    _is_delivery_or_pickup_request,
    _is_delivery_payment_question,
    _is_delivery_quote_followup,
    _is_device_condition_question,
    _is_explicit_catalog_price_request,
    _is_installment_rate_question,
    _is_payment_methods_question,
    _is_technical_assistance_request,
    _is_explicit_human_request,
    _is_physical_store_request,
    _is_pickup_schedule_request,
    _is_reservation_request,
    _is_sealed_item,
    _is_store_hours_request,
    _is_today_store_status_request,
    _is_visit_request,
    _is_visit_unavailability_message,
    _is_warranty_request,
    _normalize,
    _pickup_schedule_reply,
    _requested_iphone_model_keys,
    _reservation_policy,
    _reservation_reply,
    _store_address,
    _store_hours_reply,
    _today_label,
    _today_store_reply,
    _tomorrow_store_reply,
    _visit_date_for_request,
    _visit_day_reply,
    _visit_time_for_request,
    standalone_greeting,
)
from app.agent_rules.payments import _quoted_iphone_options
from app.trade_in import (
    is_non_apple_trade_in_request,
    is_parts_buyback_request,
    is_trade_in_request,
    trade_in_em_andamento,
)


_STORE_CONDITION_POLICY_QUESTION_RE = re.compile(
    r"\b(?:so|somente|apenas)\b.{0,25}"
    r"\b(?:trabalh\w*|vend\w*|comercializ\w*)\b.{0,35}"
    r"\b(?:semi[\s-]*nov\w*|usad\w*|lacrad\w*|nov\w*)\b"
    r"|\b(?:trabalh\w*|vend\w*|comercializ\w*)\b.{0,25}"
    r"\b(?:so|somente|apenas)\b.{0,35}"
    r"\b(?:semi[\s-]*nov\w*|usad\w*|lacrad\w*|nov\w*)\b",
    re.IGNORECASE,
)


def _try_store_condition_policy_question(self, text: str) -> AgentDecision | None:
    if (
        is_non_apple_trade_in_request(text)
        or is_parts_buyback_request(text)
        or is_trade_in_request(text)
        or not _STORE_CONDITION_POLICY_QUESTION_RE.search(_normalize(text))
    ):
        return None
    return AgentDecision(
        reply=self.faq.get("condicao")
        or "Trabalhamos com produtos seminovos e produtos novos, lacrados.",
        confidence="high",
    )


def _append_delivery_or_pickup_info(self, reply: str, text: str) -> str:
    if not _is_delivery_or_pickup_request(text):
        return reply
    information = _delivery_or_pickup_reply(self.faq, text)
    if not information:
        return reply
    return f"{reply}\n\n{information}"

def _try_delivery_payment(
    self,
    text: str,
    history: list[dict[str, str]] | None = None,
) -> AgentDecision | None:
    if _is_delivery_quote_followup(text, history):
        return AgentDecision(
            reply=(
                "Obrigado! Vou encaminhar seu endereço para um atendente confirmar "
                "a taxa e o prazo da entrega e orientar como concluir o pagamento somente por Pix antes do envio."
            ),
            handoff=True,
            handoff_reason=DELIVERY_FEE_HANDOFF_REASON,
            confidence="high",
        )

    delivery_fee_request = _is_delivery_fee_request(text, history)
    normalized = _normalize(text)
    if (
        not delivery_fee_request
        and not _is_explicit_human_request(text)
        and re.search(
            r"\b(?:entreg\w*|envi\w*|despach\w*|chega\w*|receb\w*|motoboy|sedex)\b"
            r"(?:\s+(?:e|seria|vai|fica|para|pra|ainda|so|somente))*"
            r"\s+(?:hoje|no mesmo dia|(?:em )?outro dia)\b",
            normalized,
        )
        and (
            _has_delivery_context(history)
            or re.search(
                r"\b(?:entrega|entregam|entregue|motoboy|sedex|frete|despacho)\b",
                normalized,
            )
        )
        and not re.search(r"\b(?:pronta entrega|fotos?|listas?|links?|comprovantes?)\b", normalized)
        and not re.search(r"\b(?:te|lhes?)\s+(?:entregar|enviar)\b", normalized)
    ):
        methods = set(re.findall(r"\b(?:sedex|motoboy)\b", normalized))
        if not methods:
            for entry in reversed(history or []):
                previous_methods = set(
                    re.findall(r"\b(?:sedex|motoboy)\b", _normalize(entry.get("content", "")))
                )
                if len(previous_methods) == 1:
                    methods = previous_methods
                    break
        if methods == {"sedex"}:
            reply = (
                "Para envio por Sedex, um atendente confirma a taxa e o prazo. "
                "O pagamento é antecipado."
            )
        else:
            reply = (
                "Para Curitiba e região, quando o envio é por motoboy, "
                "despachamos o aparelho no mesmo dia após a confirmação do pagamento. "
                "Um atendente confirma a taxa e a previsão de chegada."
            )
        if _office_recess() and methods != {"sedex"}:
            reply = "Enviamos por motoboy em Curitiba e região. Um atendente confirma taxa e prazo."
        reply += " Para entregas, aceitamos somente Pix antecipado."
        return AgentDecision(reply=reply, confidence="high")

    acknowledge_cannot_visit = (
        _is_visit_unavailability_message(text) and _has_delivery_context(history)
    )
    if _has_delivery_context((history or [])[-2:]) and re.fullmatch(
        r"(?:e )?(?:(?:da pra|posso|consigo|pode|aceita[m]?) )?(?:pagar )?"
        r"(?:(?:no|com|por) )?(?:cartao|credito|debito|dinheiro|parcelado|parcelar|maquininha)[?!. ]*",
        _normalize(text),
    ):
        return AgentDecision(
            reply="Para entregas, aceitamos somente Pix antecipado. Cartão e parcelamento somente no escritório."
            + (" Voltamos em 04/01/2027 às 9h." if _office_recess() else ""),
            confidence="high",
        )
    if not acknowledge_cannot_visit and not _is_delivery_payment_question(text):
        return None
    return AgentDecision(
        reply=_delivery_payment_reply(
            self.faq,
            text,
            acknowledge_cannot_visit=acknowledge_cannot_visit,
            prioritize_pickup=not delivery_fee_request,
        ),
        handoff=delivery_fee_request,
        handoff_reason=DELIVERY_FEE_HANDOFF_REASON if delivery_fee_request else None,
        confidence="high",
    )

def _try_delivery_or_pickup(
    self,
    text: str,
    history: list[dict[str, str]] | None = None,
) -> AgentDecision | None:
    delivery_fee_request = _is_delivery_fee_request(text, history)
    delivery_followup = _is_delivery_followup_request(text, history)
    pickup_schedule_request = _is_pickup_schedule_request(text)
    if (
        not (
            _is_delivery_or_pickup_request(text, history)
            or delivery_followup
            or delivery_fee_request
            or pickup_schedule_request
        )
        or _is_explicit_human_request(text)
        or _is_physical_store_request(text)
    ):
        return None
    if delivery_fee_request:
        return AgentDecision(
            reply=DELIVERY_FEE_HANDOFF_REPLY,
            handoff=True,
            handoff_reason=DELIVERY_FEE_HANDOFF_REASON,
            confidence="high",
        )
    if pickup_schedule_request:
        if _office_recess() and _visit_date_for_request(text) is not None:
            scheduled = _try_visit_scheduling(self, text, history)
            if scheduled is not None:
                return scheduled
        return AgentDecision(
            reply=_pickup_schedule_reply(self.faq, text),
            confidence="high",
        )
    reply = _delivery_or_pickup_reply(self.faq, text, force_delivery=delivery_followup)
    if not reply:
        return None
    return AgentDecision(reply=reply, confidence="high")

def _try_current_day_information(self, text: str) -> AgentDecision | None:
    if _is_current_date_request(text):
        return AgentDecision(reply=f"Hoje é {_today_label()}.", confidence="high")
    if _is_tomorrow_store_status_request(text):
        return AgentDecision(
            reply=_tomorrow_store_reply(self.faq, include_physical_store=False),
            confidence="high",
        )
    if re.fullmatch(
        r"(?:(?:voces|a loja|o escritorio) )?(?:abrem?|atendem?|funciona[m]?) "
        r"(?:(?:no|em) )?(?:dia )?0?4/0?1(?:/2027)?[?!. ]*", _normalize(text),
    ):
        requested = _visit_date_for_request(text)
        if requested and requested.date() == OFFICE_RETURN:
            return AgentDecision(
                reply="Sim, em 04/01/2027 atendemos presencialmente das 09:00 às 18:00, com horário marcado.",
                confidence="high",
            )
    closed_day = _special_closure_for_store_request(text)
    if closed_day is not None:
        return AgentDecision(
            reply=_special_closure_reply(closed_day),
            confidence="high",
        )
    if _is_today_store_status_request(text):
        return AgentDecision(
            reply=_today_store_reply(self.faq, include_physical_store=False),
            confidence="high",
        )
    return None

def _try_store_hours(self, text: str) -> AgentDecision | None:
    if not _is_store_hours_request(text):
        return None
    reply = _store_hours_reply(self.faq)
    if _is_physical_store_request(text):
        reply = f"{reply} Endereço: {_store_address(self.faq)}."
    return AgentDecision(
        reply=reply,
        confidence="high",
    )

def _try_visit_scheduling(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    is_visit = _is_visit_request(text) or (_office_recess() and _is_pickup_schedule_request(text))
    is_followup = _is_appointment_followup(text, history)
    pending_reservation = is_followup and _has_unanswered_reservation_request(history)
    is_reservation = _is_reservation_request(text) or pending_reservation
    if not (is_visit or is_reservation or is_followup):
        return None

    if is_reservation and not is_visit and not pending_reservation:
        visit_day = _visit_date_for_request(text)
        reply = _reservation_reply(self.faq, visit_day=visit_day)
        return AgentDecision(reply=reply, confidence="high")

    positive_text = "\n".join(_visit_positive_clauses(text))
    current_day = _visit_date_for_request(text)
    correction = bool(_VISIT_DATE_CORRECTION_RE.fullmatch(text))
    changed_window = bool(
        re.search(r"\b(?:semana que vem|proxima semana|outro dia)\b", _normalize(positive_text))
    ) and current_day is None
    declined = _declines_visit_day(text)
    normalized = _normalize(positive_text)
    accepts_pickup = bool(
        is_visit and not (changed_window or declined or _has_visit_date_reference(positive_text))
        and re.search(r"\b(?:agenda|agende|marque)\s+(?:pra|para)\s+mim\b", normalized)
    )
    context = (
        _appointment_context(history)
        if (is_followup or accepts_pickup) and not (changed_window or declined)
        else ""
    )
    pickup_window = bool(
        accepts_pickup and context and _is_pickup_schedule_request(context)
        and _visit_time_for_request(context) is not None
    )
    visit_day = current_day or _visit_date_for_request(context or "")
    if correction and visit_day is not None and visit_day.date() <= _store_now().date():
        visit_day = None
    first_slot_requested = _requests_first_visit_slot(positive_text)
    visit_time = _visit_time_for_request(positive_text)
    if visit_day is not None and not _is_business_weekday(visit_day):
        reply = (
            _reservation_reply(self.faq, visit_day=visit_day)
            if is_reservation
            else _visit_day_reply(visit_day)
        )
        return AgentDecision(reply=reply, confidence="high")
    if visit_day is None and _office_recess() and not is_reservation:
        return AgentDecision(reply=_recess_reply(), confidence="high")
    requested_time = visit_time or (_visit_time_for_request(context) if pickup_window else None)
    if (
        visit_day is not None
        and (_office_recess() or visit_day.date() == OFFICE_RETURN)
        and requested_time
        and not "09:00" <= requested_time < "18:00"
    ):
        return AgentDecision(
            reply=(
                f"Em {_today_label(visit_day)}, {requested_time} fica fora do expediente. "
                "Qual horário a partir das 9h e antes das 18h prefere?"
            ),
            confidence="high",
        )
    if visit_day is not None and pickup_window:
        return AgentDecision(
            reply=(
                "Vou encaminhar sua solicitação de retirada para "
                f"{_today_label(visit_day)}, no período que você informou, "
                f"para um atendente confirmar. Endereço: {_store_address(self.faq)}"
            ),
            handoff=True,
            handoff_reason="Agendamento de retirada solicitado; atendente deve confirmar o horário",
            confidence="high",
        )
    if visit_day is not None and (visit_time is not None or first_slot_requested) and not correction:
        address = self.faq.get("address") or (
            "Avenida Nossa Senhora da Luz, 1341 - Jardim Social, Curitiba - PR, 82520-060"
        )
        if first_slot_requested and visit_time is None:
            visit_time = "09:00"
        reply = (
            "Perfeito 😊 Vou registrar a solicitação da sua visita para "
            f"{_today_label(visit_day)}, às {visit_time}, e encaminhar para um "
            "atendente confirmar. O atendimento é feito com horário marcado. "
            f"Endereço: {address}"
        )
        if is_reservation:
            reply = (
                f"{_reservation_policy(self.faq)} Não consigo garantir que o aparelho "
                f"continue disponível até a visita. {reply}"
            )
        return AgentDecision(
            reply=reply,
            handoff=True,
            handoff_reason="Agendamento de visita solicitado; atendente deve confirmar o horário",
            confidence="high",
        )

    if is_reservation:
        visit_day = _visit_date_for_request(text)
        return AgentDecision(
            reply=_reservation_reply(self.faq, visit_day=visit_day),
            confidence="high",
        )

    if (
        current_day is not None
        and current_day.date() == (_store_now() + timedelta(days=1)).date()
        and re.search(r"\bamanha\b", _normalize(positive_text))
    ):
        reply = _tomorrow_store_reply(self.faq)
        return AgentDecision(reply=reply, confidence="high")

    if visit_day is not None:
        reply = _visit_day_reply(visit_day)
        if correction:
            reply = f"Você tem razão, desculpa pela confusão. {reply}"
        return AgentDecision(reply=reply, confidence="high")

    if changed_window or declined or correction or context is None or _has_visit_date_reference(positive_text):
        if correction:
            intro = "Você tem razão, desculpa pela confusão. "
        elif changed_window and "outro dia" not in _normalize(positive_text):
            intro = "Podemos ver um horário para a semana que vem. "
        else:
            intro = "Sem problema. "
        return AgentDecision(
            reply=f"{intro}Qual dia e horário ficam melhores para você?",
            confidence="high",
        )

    reply = _today_store_reply(self.faq)
    return AgentDecision(reply=reply, confidence="high")

def _try_physical_store(self, text: str) -> AgentDecision | None:
    if not _is_physical_store_request(text):
        return None
    reply = _today_store_reply(self.faq)
    return AgentDecision(reply=reply, confidence="high")


# This bounded composite route only handles FAQ-style questions about a
# current purchase. Quotes, links, delivery and simulations keep their routes.
_CATALOG_FAQ_SPLIT_RE = re.compile(
    r"[?!;\n]+|\s+e\s+(?=(?:tem\s+garantia|qual\s+(?:a\s+)?garantia|"
    r"(?:voces\s+)?parcelam?\b|em\s+ate\s+quantas\b))"
)
_CAPA_RE = re.compile(r"\b(?:capinhas?|capas?|cases?|peliculas?|protetor(?:es)?\s+de\s+camera)\b")
_OTHER_ACCESSORY_RE = re.compile(r"\b(?:peliculas?|protetor(?:es)?\s+de\s+camera)\b")
_CHARGER_RE = re.compile(r"\b(?:carregador(?:es)?|fontes?|cabos?)\b")
_INCLUDED_RE = re.compile(r"\b(?:tem|vem|acompanha\w*|inclui\w*|inclus\w*|brinde|gratis)\b")
_GENERAL_INSTALLMENTS_RE = re.compile(
    r"(?:e\s+)?(?:(?:voce|voces|vc|vcs)\s+)?"
    r"(?:parcelam?|da\s+(?:pra|para)\s+parcelar|pode\s+parcelar|"
    r"parcela(?:m)?\s+no\s+cartao(?:\s+de\s+credito)?|"
    r"(?:em\s+)?(?:ate\s+)?quantas\s+vezes\s+(?:parcela(?:m)?|da))"
)
_DEVICE_STATE_RE = re.compile(
    r"\b(?:como\s+(?:esta|estao|e|sao)|qual\s+(?:e|o|a)|quais\s+sao)\b"
    r".{0,24}\b(?:condic(?:ao|oes)|estado)\b"
    r".{0,26}\b(?:aparelho|celular|iphone|unidade|dele|dela)\b"
)
_GENERAL_WARRANTY_RE = re.compile(
    r"\b(?:tem|possui|qual|quanto|quanto\s+tempo|prazo|duracao)\b.{0,35}\bgarantia\b"
    r"|^\s*(?:e\s+)?garantia(?:\s+de\s+quanto\s+tempo)?\s*$"
)
_SPECIAL_FAQ_CUE_RE = re.compile(
    r"\b(?:entrega|frete|retirada|agendar|motoboy|sedex|fotos?|imagens?|"
    r"link|boleto|pix|reembolso|devolucao|assistencia|consert\w*|"
    r"simul\w*|em\s+\d{1,2}\s*(?:x|vezes)|"
    r"meu\s+(?:aparelho|iphone|celular)|comprei|cobre|cobertura|"
    r"garantia\s+(?:da\s+apple|apple|estendida|ate\b))\b"
)


def _catalog_offer_policy_scope(
    text: str, history: list[dict[str, str]] | None,
) -> tuple[bool, bool] | None:
    normalized = _normalize(text)
    context_models = set(_requested_iphone_model_keys(text))
    if _has_seminovo_reference(normalized) or _has_sealed_reference(normalized):
        return _has_seminovo_reference(normalized), _has_sealed_reference(normalized)
    for entry in reversed(history or []):
        if entry.get("role") != "assistant":
            continue
        offer = entry.get("content", "")
        quote = _normalize(offer)
        if not (_has_product_reference(quote) and re.search(r"\br\$\s*\d", quote)):
            continue
        if context_models:
            if not context_models.issubset(_requested_iphone_model_keys(offer)):
                break
            if _has_seminovo_reference(quote) and _has_sealed_reference(quote):
                options = [
                    _normalize(query)
                    for _, query, _ in _quoted_iphone_options(offer, require_capacity=False)
                    if context_models.intersection(_requested_iphone_model_keys(query))
                ]
                policies = {
                    (_has_seminovo_reference(option), _has_explicit_sealed_condition(option))
                    for option in options
                }
                if len(policies) == 1:
                    return policies.pop()
                return False, False
        # Stop at the most recent offer even when its condition is mixed or
        # absent. An older quote must not decide the new unit's coverage.
        return _has_seminovo_reference(quote), _has_sealed_reference(quote)
    if context_models:
        return False, False
    return None


async def _try_catalog_multiple_questions(
    self, text: str, history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    normalized = _normalize(text)
    if (
        _SPECIAL_FAQ_CUE_RE.search(normalized)
        or _is_technical_assistance_request(text)
        or _is_explicit_catalog_price_request(text)
        or trade_in_em_andamento(history)
        or is_trade_in_request(text)
    ):
        return None
    scope = _catalog_offer_policy_scope(text, history)
    if scope is None:
        return None

    intents: set[str] = set()
    asks_gift = False
    asks_other_accessory = False
    for clause in _CATALOG_FAQ_SPLIT_RE.split(text):
        clause = _normalize(clause).strip(" .,:")
        if not clause or standalone_greeting(clause) or _CATALOG_CONTEXT_ACKNOWLEDGEMENT_RE.fullmatch(clause):
            continue
        clause_intents: set[str] = set()
        if _DEVICE_STATE_RE.search(clause) or _is_device_condition_question(clause):
            clause_intents.add("condition")
        if _GENERAL_WARRANTY_RE.search(clause):
            clause_intents.add("warranty")
        if _is_installment_rate_question(clause):
            clause_intents.add("rates")
        if _INCLUDED_RE.search(clause):
            if _CHARGER_RE.search(clause):
                clause_intents.add("charger")
            if _CAPA_RE.search(clause):
                clause_intents.add("case")
                asks_gift |= bool(re.search(r"\b(?:brinde|gratis|gratuit\w*)\b", clause))
                asks_other_accessory |= bool(_OTHER_ACCESSORY_RE.search(clause))
        if _GENERAL_INSTALLMENTS_RE.fullmatch(clause):
            clause_intents.add("installments")
        elif _is_payment_methods_question(clause):
            clause_intents.add("payment")
        if not clause_intents:
            return None
        intents.update(clause_intents)
    if (
        len(intents) < 2
        or not (intents & {"charger", "case", "condition"})
        or (intents == {"charger", "case"} and not asks_gift)
    ):
        # The established accessories reply already answers this single-topic turn.
        return None

    used, sealed = scope
    known_used = used and not sealed
    known_sealed = sealed and not used
    replies: list[str] = []
    if "condition" in intents:
        description = "As opções são seminovas. " if known_used else ""
        replies.append(
            f"Estado do aparelho: {description}O catálogo não confirma o estado físico de cada unidade. "
            "Vou encaminhar para um atendente verificar esse detalhe com você."
        )
    if "warranty" in intents:
        policy = "garantia_seminovos" if known_used else "garantia_lacrados" if known_sealed else "garantia"
        replies.append(f"Garantia: {self.faq.get(policy)}")
    if "charger" in intents:
        charger_lines = [
            self.faq.get(topic)
            for topic, include in (
                ("carregador_seminovo", not known_sealed),
                ("carregador_lacrado", not known_used),
            )
            if include
        ]
        replies.append(f"Carregador: {' '.join(charger_lines)}")
    if "case" in intents:
        case_topic = "capinhas"
        if asks_gift:
            case_topic = "acessorios_brinde" if asks_other_accessory else "capinha_brinde"
        case_policy = self.faq.get(case_topic)
        replies.append(f"Acessórios: {case_policy}")
    if "payment" in intents:
        replies.append(f"Pagamento: {self.faq.get('pagamento')}")
    elif "installments" in intents:
        replies.append(f"Parcelamento: {self.faq.get('parcelamento')}")
    if "rates" in intents:
        rates = await self._try_installment_rate_question(text, history)
        if rates is not None:
            replies.append(rates.reply)
    return AgentDecision(
        reply="\n\n".join(replies),
        handoff="condition" in intents,
        handoff_reason=CONDITION_HANDOFF_REASON if "condition" in intents else None,
        confidence="high",
    )


_TRADE_IN_WARRANTY_STATUS_RE = re.compile(
    r"\b(?:"
    r"(?:ja\s+)?(?:acabou|terminou|venceu|expirou)\b.{0,40}\bgarantia\b"
    r"|\bgarantia\b.{0,40}\b(?:ja\s+)?(?:acabou|terminou|venceu|expirou)\b"
    r"|sem\s+(?:a\s+)?garantia\b"
    r"|(?:ja\s+)?nao\s+(?:tem|tenho|possui|possuo)\s+(?:mais\s+)?(?:a\s+)?garantia\b"
    r"|nao\s+(?:esta|ta)\s+(?:mais\s+)?(?:na\s+)?garantia\b"
    r")"
)
_STORE_WARRANTY_REFERENCE_RE = re.compile(
    r"\b(?:voces|loja|seminov\w*|semis|lacrad\w*)\b"
)
_CUSTOMER_DEVICE_OWNERSHIP_RE = re.compile(
    r"\b(?:meu|minha|meus|minhas|peguei|comprei|adquiri|ganhei)\b"
)


def _is_trade_in_warranty_status(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    if not trade_in_em_andamento(history) or "?" in text:
        return False
    normalized = _normalize(text)
    if (
        _STORE_WARRANTY_REFERENCE_RE.search(normalized)
        and not _CUSTOMER_DEVICE_OWNERSHIP_RE.search(normalized)
    ):
        return False
    return bool(_TRADE_IN_WARRANTY_STATUS_RE.search(normalized))


async def _try_warranty(
    self,
    text: str,
    history: list[dict[str, str]] | None,
) -> AgentDecision | None:
    if not _is_warranty_request(text):
        return None
    if _is_trade_in_warranty_status(text, history):
        return None

    normalized = _normalize(text)
    has_sealed = _has_sealed_reference(normalized)
    has_seminovo = _has_seminovo_reference(normalized)
    kind: str | None = None
    if has_sealed and not has_seminovo:
        kind = "sealed"
    elif has_seminovo and not has_sealed:
        kind = "seminovo"
    else:
        previous_user_messages = [
            item.get("content", "").strip()
            for item in (history or [])
            if item.get("role") == "user" and item.get("content", "").strip()
        ]
        has_product_context = _has_product_reference(normalized) or any(
            _has_product_reference(_normalize(message))
            for message in previous_user_messages[-3:]
        )
        last_offer = next(
            (item.get("content", "") for item in reversed(history or []) if item.get("role") == "assistant"),
            "",
        )
        mixed_catalog = (
            "📱 Seminovos" in last_offer and "📦" in last_offer
            and not _has_product_reference(normalized)
        )
        if has_product_context and not mixed_catalog:
            try:
                items = await self.cache.search(
                    _installment_context_query(text, history),
                    limit=3,
                )
            except Exception:
                items = []
            if items:
                kind = "sealed" if _is_sealed_item(items[0]) else "seminovo"

    include_accessories = "acompanha" in normalized or _is_accessory_inclusion_question(text)
    if kind == "sealed":
        reply = self.faq.get("garantia_lacrados") or (
            "Produtos novos lacrados têm garantia de 1 ano pela Apple."
        )
        if include_accessories:
            reply = f"{reply} {self.faq.get('lacrados')}".strip()
    elif kind == "seminovo":
        reply = self.faq.get("garantia_seminovos") or (
            "Produtos seminovos têm garantia de 90 dias."
        )
        if include_accessories:
            reply = f"{reply} {self.faq.get('seminovos')}".strip()
    else:
        reply = self.faq.get("garantia") or (
            "Produtos seminovos têm garantia de 90 dias. "
            "Produtos novos lacrados têm garantia de 1 ano pela Apple."
        )
        if include_accessories:
            reply = (
                f"{reply} {self.faq.get('seminovos')} "
                f"{self.faq.get('lacrados')}"
            ).strip()
    if kind == "seminovo":
        # WhatsApp can deliver a separate price question in the warranty turn.
        # Resolve its models from the customer's request and apply the new condition.
        for part in re.split(r"\r?\n|(?<=\?)\s+", text):
            price_question = _normalize(part)
            if _is_warranty_request(part) or _has_sealed_reference(price_question):
                continue
            if not (
                _is_explicit_catalog_price_request(part)
                or re.search(
                    r"\b(?:valor(?:es)?|precos?)\s+(?:deles?|delas?|desses?|dessas?)\b",
                    price_question,
                )
            ):
                continue
            if re.search(r"\b(?:parcel\w*|juros|entrada|frete)\b", price_question):
                continue
            query = part
            if not _has_product_reference(price_question):
                models = _requested_iphone_model_keys(
                    _customer_product_request_context_query(part, history)
                )
                if not models:
                    break
                model_names = " e ".join(
                    f"iPhone {str(number).upper()} {variant.title()}".strip()
                    for number, variant in models
                )
                query = f"{model_names}. {query}"
            quote = await self._try_product_availability(
                f"{query} seminovo",
                report_unavailable_models=True,
            )
            if quote is not None:
                return quote.model_copy(update={"reply": f"{reply}\n\n{quote.reply}"})
            reply += "\n\nNão consegui confirmar os valores dos seminovos agora."
            break
    return AgentDecision(reply=reply, confidence="high")

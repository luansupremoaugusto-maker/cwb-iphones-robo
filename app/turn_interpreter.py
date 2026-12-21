"""Select and interpret ambiguous customer turns."""

from __future__ import annotations

import asyncio
import re
import time

from agents import Agent, ModelSettings, Runner

from app.adapters.catalog_cache import (
    _requested_iphone_model_keys,
    _requested_photo_condition,
)
from app.agent_rules.text import _normalize, standalone_greeting
from app.config import Settings
from app.installments import format_brl
from app.schemas import AgentDecision, TurnInterpretation
from app.trade_in import (
    is_completed_trade_in_form,
    is_downgrade_request,
    is_non_apple_trade_in_request,
    is_parts_buyback_request,
    is_trade_in_context_request,
    is_trade_in_request,
    is_unlabeled_trade_in_form_response,
    trade_in_catalog_target,
    trade_in_em_andamento,
)

TURN_INTERPRETER_INSTRUCTIONS = """
Leia o histórico recente e o turno atual do cliente como uma conversa, inclusive
quando o turno reunir várias mensagens curtas do WhatsApp. Devolva somente a
interpretação estruturada solicitada.

Separe intenções simultâneas e diferencie: pedido para agir agora, possibilidade
futura/hipotética e sugestão anterior recusada. Preserve modelos, capacidades,
cores, condições, valores de entrada e prazo que o cliente realmente mencionou.
Não transforme uma possibilidade futura em pedido atual. Não conclua estoque,
preço, parcelamento, garantia ou política da loja; esses fatos vêm de outras
fontes. Não classifique compra de aparelho como avaliação/troca sem sinais de que
o cliente oferece um aparelho próprio. Se o pedido atual ainda puder ter mais de
uma leitura plausível, marque needs_clarification e escreva uma pergunta curta em
português brasileiro.

Use catalog_product para o aparelho que o cliente quer comprar e trade_in_device
para o aparelho próprio somente quando ele pedir avaliação agora. Se ele só quiser
ver estoque antes de decidir sobre a troca, indique apenas catalog como intenção
atual. Se ele pedir a avaliação somente se o aparelho desejado estiver disponível,
marque trade_in_only_if_available. Use photo_product e installment_product para
os aparelhos de cada pedido, mesmo que sejam diferentes. Preencha esses campos só com a identificação do
produto, incluindo modelo, capacidade, cor e condição quando identificáveis.
Quando o cliente corrigir uma cotação e pedir a mesma entrada, use a variante
corrigida em installment_product e preserve os atributos compatíveis da cotação.
Quando o cliente descartar uma opção, identifique apenas a opção atual em
catalog_product. Para referências à posição na última lista, identifique o produto
da linha indicada com capacidade, cor e condição, sem preço nem bateria.
Se houver duas referências plausíveis para um produto, peça esclarecimento.
""".strip()


def _should_use_turn_interpreter(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    """Select turns where the regex routes can benefit from contextual reading."""
    import app.agent as rules

    normalized = _normalize(text)
    if not normalized:
        return False

    # Preserve the dedicated evaluation workflow and its exact state transitions.
    if (
        trade_in_em_andamento(history)
        or is_completed_trade_in_form(text)
        or is_unlabeled_trade_in_form_response(text, history)
        or is_downgrade_request(text)
        or is_non_apple_trade_in_request(text)
        or trade_in_catalog_target(text)
        or is_trade_in_request(text)
        or is_trade_in_context_request(text, history)
    ):
        return False

    model_keys = set(_requested_iphone_model_keys(text))
    has_ambiguity_marker = bool(
        re.search(
            r"\b(?:nao|nem|mas|porem|talvez|quem\s+sabe|se|caso|"
            r"depois|mais\s+tarde|futuro|futura|ano\s+que\s+vem|"
            r"fim\s+do\s+ano|mais\s+perto|na\s+verdade|em\s+vez\s+de|"
            r"ou|tambem|outro|outra)\b",
            normalized,
        )
    )
    # A greeting in a WhatsApp batch does not make a clear quote ambiguous.
    substantive_lines = [
        line
        for line in text.splitlines()
        if line.strip()
        and not standalone_greeting(line)
        and _normalize(line).strip(" !?.,") != "tudo bem"
    ]
    if len(model_keys) > 1 and (has_ambiguity_marker or len(substantive_lines) > 1):
        return True

    # Conflicting service cues often arrive together in one WhatsApp batch.
    intent_cues = (
        bool(re.search(r"\b(?:foto|fotos|imagem|imagens)\b", normalized)),
        bool(re.search(r"\b(?:parcel\w*|entrada|sinal|cartao|parcelas?)\b", normalized)),
        bool(rules._has_product_reference(normalized)),
        bool(re.search(r"\b(?:entrega|retirada|visita|endereco|horario)\b", normalized)),
    )
    if sum(intent_cues) >= 2:
        return True

    words = normalized.split()
    last_assistant = next(
        (
            _normalize(entry.get("content", ""))
            for entry in reversed(history or [])
            if entry.get("role") == "assistant" and entry.get("content", "").strip()
        ),
        "",
    )
    is_short_contextual_reply = (
        len(words) <= 7
        and bool(re.search(r"\b(?:sim|nao|esse|essa|isso|aquele|aquela|outro|outra)\b", normalized))
        and "?" in last_assistant
        and rules._has_recent_catalog_product_context(history)
    )
    return is_short_contextual_reply


def _is_photo_installment_simulation_request(text: str) -> bool:
    """Recognize a photo request that also asks for a product installment simulation."""
    import app.agent as rules

    if not rules._is_explicit_photo_request(text):
        return False

    normalized = _normalize(text)
    if rules._is_full_installment_request(text):
        return True

    has_installment_count = rules._requested_installments(text) is not None
    has_simulation_action = bool(re.search(r"\b(?:simul\w*|parcel\w*|fica)\b", normalized))
    return has_installment_count and has_simulation_action


def _should_use_early_photo_installment_interpreter(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    """Interpret only combined photo and simulation turns before the photo shortcut."""
    return _is_photo_installment_simulation_request(text) and _should_use_turn_interpreter(
        text,
        history,
    )


def _is_grouped_photo_installment_request(text: str) -> bool:
    import app.agent as rules

    return (
        len([line for line in text.splitlines() if line.strip()]) > 1
        and rules._is_explicit_photo_request(text)
        and bool(re.search(r"\b(?:parcel\w*|simul\w*)\b", _normalize(text)))
        and not rules._is_installment_rate_question(text)
    )


def _is_trade_in_catalog_conflict(text: str) -> bool:
    normalized = _normalize(text)
    return bool(
        re.search(r"\b(?:mas|porem|se|caso|primeiro|por enquanto|na verdade)\b", normalized)
        and re.search(r"\b(?:tem|tiver|disponivel|estoque|comprar)\b", normalized)
        and (
            is_trade_in_request(text)
            or re.search(r"\b(?:meu iphone|(?:eu )?tenho (?:um|o)|troca|trocar)\b", normalized)
        )
        and not is_parts_buyback_request(text)
    )


def _is_same_entry_quote_correction(text: str) -> bool:
    import app.agent as rules

    normalized = _normalize(text)
    return bool(
        re.search(r"\b(?:mesm[oa] (?:entrada|sinal)|(?:entrada|sinal) igual)\b", normalized)
        and (rules._has_product_reference(normalized) or rules._requested_capacity_keys(normalized))
    )


def build_turn_interpreter(settings: Settings) -> Agent:
    """Build a small structured-output pass for ambiguous conversational turns."""
    return Agent(
        name="Interpretação contextual do atendimento",
        instructions=TURN_INTERPRETER_INSTRUCTIONS,
        model=settings.openai_model,
        model_settings=ModelSettings(
            reasoning={"effort": "low"},
            verbosity="low",
        ),
        output_type=TurnInterpretation,
    )


def _catalog_choices(text: str, history: list[dict[str, str]] | None) -> list[str]:
    """Only offer evidence from a replacement request or the last explicit list."""
    current = _normalize(text).strip(" ?!.")
    if not current or trade_in_em_andamento(history):
        return []
    replacement = re.fullmatch(
        r"(?:esquece|deixa pra la|nao quero mais|descarta) (?:o )?(?:iphone )?"
        r"1\d(?: pro max| pro| plus| mini)?[,!. ]+"
        r"(?:agora )?(?:quero|prefiro|ve|confere|tem|quanto custa|quanto fica) "
        r"(?:agora )?(?:o |um )?(?:iphone )?(1\d(?: pro max| pro| mini| plus| e)?"
        r"(?: (?:de )?(?:64|128|256|512)(?: gb)?)?(?: (?:preto|azul|branco|rosa|verde|amarelo))?"
        r"(?: (?:seminovo|lacrado))?)(?: agora)?",
        current,
    )
    if replacement:
        return [f"iPhone {replacement[1]}"]
    if not history or history[-1].get("role") != "assistant":
        return []
    selection = re.fullmatch(
        r"(?:e |quanto (?:fica|custa|sai) |qual (?:o )?(?:valor|preco) |tem |ainda tem )?"
        r"(?:(?:d?o|aquele|daquele) )?(?P<position>primeiro|segundo|terceiro|ultimo|penultimo|do meio)"
        r"(?: (?:da lista|que voce mostrou|disponivel|em estoque))?",
        current,
    )
    relative = re.fullmatch(
        r"(?:quanto (?:fica|custa|sai) |ainda tem |tem )?(?:o|aquele) que "
        r"(?:vem|veio|esta|aparece|voce mostrou) (?:logo |imediatamente )?"
        r"(?:antes|depois|acima|abaixo) d[oa] [a-z0-9 ]{2,32}", current,
    )
    if not selection and not relative:
        return []
    if relative and re.search(r"\b(?:entrada|parcela\w*|troca|foto\w*|cartao|pix|entrega)\b", current):
        return []
    rows = []
    for line in history[-1].get("content", "").splitlines():
        if "R$" not in line:
            continue
        label = line.split("R$", 1)[0].strip(" •*-—")
        if not re.match(r"^iphone\s", label, re.I) or len(_requested_iphone_model_keys(label)) != 1:
            return []
        rows.append(label)
    if len(rows) < 2:
        return []
    if relative:
        return rows
    positions = {"primeiro": 0, "segundo": 1, "terceiro": 2, "ultimo": -1, "penultimo": -2}
    if len(rows) % 2:
        positions["do meio"] = len(rows) // 2
    index = positions.get(selection["position"])
    if index is None or index >= len(rows):
        return []
    return [rows[index]]


def _variant(label: str):
    import app.agent as rules

    return (
        _requested_iphone_model_keys(label),
        rules._requested_capacity_keys(label),
        rules._requested_catalog_colors(label, []),
        _requested_photo_condition(label),
    )


class TurnInterpreter:
    async def _resolve_catalog_choice(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        choices: list[str],
    ) -> AgentDecision:
        """The model selects a variant. Only customer or catalog text reaches inventory."""
        reading = await self._interpret_turn(text, history)
        if (
            reading
            and reading.confidence != "low"
            and not reading.needs_clarification
            and set(reading.intents) == {"catalog"}
            and reading.catalog_product
        ):
            variant = _variant(reading.catalog_product)
            matches = [label for label in choices if _variant(label) == variant]
            if len(matches) == 1:
                decision = await self._try_product_availability(
                    f"Tem {matches[0]} disponível?",
                    report_unavailable_models=True,
                    offer_other_models=False,
                )
                if decision is not None:
                    return decision
        return AgentDecision(
            reply="Pode confirmar o modelo, a capacidade e a cor que você quer consultar?",
            confidence="medium",
        )

    async def _try_semantic_response(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        image_description: str | None,
    ) -> tuple[TurnInterpretation | None, bool, AgentDecision | None]:
        """Keep the interpretation and track whether the customer agent already ran."""
        interpretation = await self._interpret_turn(text, history, image_description=image_description)
        if interpretation is None or interpretation.confidence == "low":
            return interpretation, False, None
        question = (interpretation.clarification_question or "").strip()
        if interpretation.needs_clarification and question:
            return (
                interpretation,
                False,
                AgentDecision(reply=question, confidence=interpretation.confidence),
            )
        if self.settings.direct_execution_enabled and not image_description and not interpretation.needs_clarification:
            decision = await self._execute_interpretation(interpretation, text, history)
            if decision is not None:
                from app.safety import protect_customer_decision
                return interpretation, False, protect_customer_decision(self._sanitize_image_urls(decision))
        decision = await self._run_customer_agent(
            text,
            history,
            image_description=image_description,
            interpretation=interpretation,
        )
        if decision is not None and decision.confidence == "low":
            decision = None
        return interpretation, True, decision

    async def _execute_interpretation(self, reading, text, history):
        """Use original customer text for all filters. Never execute a model-supplied query."""
        from app.agent_handlers.photo_requests import resolve_photo_request
        if reading.future_or_hypothetical_interest or reading.rejected_suggestions:
            return None
        intents = set(reading.intents)
        if intents == {"catalog"} and reading.catalog_product and _requested_iphone_model_keys(text):
            if _variant(text) == _variant(reading.catalog_product):
                return await self._try_product_availability(
                    text, history=history, report_unavailable_models=True, offer_other_models=False
                )
        if intents == {"photos", "installments"} and reading.photo_product and reading.installment_product:
            if (_is_photo_installment_simulation_request(text) and _requested_iphone_model_keys(text)
                    and _variant(text) == _variant(reading.photo_product) == _variant(reading.installment_product)):
                return await resolve_photo_request(self, text, history, None)
        if intents == {"visit"}:
            return self._try_visit_scheduling(text, history)
        if intents == {"store_information"}:
            return self._try_delivery_or_pickup(text, history) or self._try_store_hours(text)
        return None

    async def _interpret_turn(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        image_description: str | None = None,
    ) -> TurnInterpretation | None:
        if self.turn_interpreter is None:
            return None

        context_lines = []
        for item in (history or [])[-12:]:
            role = "Cliente" if item.get("role") == "user" else "Atendente virtual"
            context_lines.append(f"{role}: {item.get('content', '')}")
        current = text.strip() or "O cliente enviou uma mensagem sem texto."
        if image_description:
            current += f"\nDescrição cautelosa da imagem: {image_description}"
        prompt = "\n".join(
            [
                *context_lines,
                "Turno atual do cliente:",
                current,
            ]
        )
        return await self._run_interpreter(self.turn_interpreter, prompt, "turn_interpreter", TurnInterpretation)

    async def _run_interpreter(self, agent, prompt, stage, schema):
        started_at = time.perf_counter()
        try:
            call = Runner.run(agent, prompt, max_turns=1)
            result = await asyncio.wait_for(call, timeout=12) if stage != "turn_interpreter" else await call
        except Exception as exc:
            self._record_model_run(stage, started_at, error=exc)
            # A failed interpretation should leave the established deterministic
            # handlers available for this turn.
            return None
        self._record_model_run(stage, started_at, result=result)
        try:
            output = result.final_output
            return (
                output
                if isinstance(output, schema)
                else schema.model_validate(output)
            )
        except Exception:
            return None

    async def _resolve_contextual_turn(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        image_description: str | None,
        *,
        trade_conflict: bool,
        quote_correction: bool,
    ) -> AgentDecision | None:
        import app.agent as rules

        interpretation = await self._interpret_turn(text, history, image_description)
        if interpretation is None or interpretation.confidence == "low":
            return None
        if interpretation.needs_clarification:
            question = (interpretation.clarification_question or "").strip()
            return AgentDecision(reply=question, confidence="medium") if question else None
        intents = set(interpretation.intents)
        if trade_conflict:
            product = interpretation.catalog_product
            if not product or intents not in ({"catalog"}, {"catalog", "trade_in"}):
                return None
            if "trade_in" in intents:
                if not interpretation.trade_in_device:
                    return None
                return await self._try_trade_in_with_catalog_target(
                    f"Tem {product} disponível?",
                    form_completed=False,
                    form_already_sent=trade_in_em_andamento(history),
                    only_if_available=interpretation.trade_in_only_if_available,
                )
            catalog_query = f"Tem {product} disponível?"
            budget = rules._extract_budget_limit(text)
            if budget is not None:
                catalog_query = f"Tem {product} disponível até {format_brl(budget)}?"
            return await self._try_product_availability(
                catalog_query,
                report_unavailable_models=True,
                offer_other_models=False,
            )

        product = interpretation.installment_product
        if (
            "installments" not in intents
            or not product
            or not rules._has_product_reference(_normalize(product))
        ):
            return None
        installment_query = f"Quanto fica parcelado o {product}?"
        if quote_correction:
            if intents != {"installments"}:
                return None
            capacities = rules._requested_capacity_keys(text)
            if capacities and capacities != rules._requested_capacity_keys(product):
                return None
            models = _requested_iphone_model_keys(text)
            if models and models != _requested_iphone_model_keys(product):
                return None
            entry = rules._extract_entry_amount(text)
            for message in reversed((history or [])[-12:]):
                if entry is not None:
                    break
                previous = message.get("content", "")
                if message.get("role") == "user" and re.match(
                    r"^(?:(?:agora|entao|na verdade)[, ]+)?"
                    r"(?:(?:quero|prefiro|simul\w*|faz\w*|pode ser|pode simular)\s+"
                    r"(?:(?:simular|fazer|parcelar)\s+)?)?"
                    r"sem\s+(?:dar\s+)?entrada\b",
                    _normalize(previous),
                ):
                    return await self._try_full_installment_table(installment_query, None)
                entry = rules._extract_entry_amount(previous)
            if entry is None:
                return AgentDecision(reply="Qual foi o valor da entrada que você quer manter?")
            decision = await self._try_entry_installment(
                f"{installment_query} Com entrada de {format_brl(entry)}.", None
            )
            return decision or AgentDecision(
                reply=f"Ainda preciso confirmar a simulação de {product} com entrada de {format_brl(entry)}.",
                confidence="medium",
            )

        photo_product = interpretation.photo_product
        if intents != {"photos", "installments"} or not photo_product:
            return None
        photos = await self._try_product_photos(f"Me manda fotos de {photo_product}", None)
        entry = rules._extract_entry_amount(text)
        from app.agent_handlers.payments import _is_half_pix_installment_request

        if _is_half_pix_installment_request(text):
            installments = await self._try_entry_installment(
                f"{installment_query} Metade no Pix e metade no cartão.", None
            )
        elif entry is not None:
            installments = await self._try_entry_installment(
                f"{installment_query} Com entrada de {format_brl(entry)}.", None
            )
        else:
            installments = await self._try_full_installment_table(installment_query, None)
        replies = [
            photos.reply if photos else f"Ainda preciso confirmar as fotos de {photo_product}.",
            installments.reply if installments else f"Ainda preciso confirmar as parcelas de {product}.",
        ]
        decisions = [decision for decision in (photos, installments) if decision is not None]
        handoff = next((decision for decision in decisions if decision.handoff), None)
        confidence = "medium"
        if any(decision.confidence == "low" for decision in decisions):
            confidence = "low"
        elif len(decisions) == 2 and all(decision.confidence == "high" for decision in decisions):
            confidence = "high"
        return AgentDecision(
            reply="\n\n".join(replies),
            handoff=handoff is not None,
            handoff_reason=handoff.handoff_reason if handoff else None,
            confidence=confidence,
            product_references=list(
                dict.fromkeys(
                    reference for decision in decisions for reference in decision.product_references
                )
            ),
            image_urls=photos.image_urls if photos else [],
        )

"""Priority stage of the ordered customer response pipeline."""

from __future__ import annotations

import re

from app.adapters.catalog_cache import (
    _requested_iphone_model_keys,
)
from app.agent import (
    _has_sealed_reference,
    _has_seminovo_reference,
    _iphone_models_without_screen_size,
    _is_card_limit_objection,
    _is_explicit_photo_request,
    _is_monthly_pix_request,
    _is_original_box_question,
    _is_photo_retry_request,
    _is_screen_size_question,
    _is_seller_handoff_request,
    _normalize,
    _product_context_query,
    _recent_photographed_product,
    _requested_capacity_keys,
    _requested_catalog_colors,
    standalone_greeting,
)
from app.agent_rules.store import DELIVERY_PIX, _office_recess
from app.safety import protect_customer_decision
from app.schemas import AgentDecision
from app.trade_in import (
    trade_in_em_andamento,
)


async def route_priority(self, text, history, image_description, quoted_offer) -> AgentDecision | None:
    if _is_original_box_question(text):
        return AgentDecision(
            reply=(
                "Vou pedir para um atendente confirmar se esse aparelho "
                "acompanha a caixa original e quais acessórios vêm com ele."
            ),
            handoff=True,
            handoff_reason="Confirmar caixa original e acessórios da unidade anunciada",
            confidence="high",
        )
    if not image_description:
        normalized_text = _normalize(text)
        if re.fullmatch(
            r"(?:gostaria de|quero|queria) (?:mais )?informacoes sobre um iphone[.!?]*",
            normalized_text,
        ):
            return AgentDecision(
                reply="Claro! Qual modelo de iPhone você tem em mente? Se viu um anúncio, pode mandar um print.",
                confidence="high",
            )
        if re.fullmatch(
            r"https?://(?:(?:www|m)\.)?facebook\.com/share/\S+",
            text.strip(),
            re.IGNORECASE,
        ):
            return AgentDecision(
                reply="Não consigo identificar o aparelho só pelo link do Facebook. Pode mandar um print do anúncio ou escrever o modelo e a cor?",
                confidence="high",
            )
        from app.agent_handlers.payments import _try_card_price_comparison

        card_price_comparison = _try_card_price_comparison(
            text, [*(history or []), quoted_offer] if quoted_offer else history
        )
        if card_price_comparison is not None:
            return protect_customer_decision(card_price_comparison)

        if _is_seller_handoff_request(text):
            return AgentDecision(
                reply="Claro! Vou encaminhar seu atendimento para um vendedor.",
                handoff=True,
                handoff_reason="Cliente pediu para conversar com um vendedor",
                confidence="high",
            )
        if _is_monthly_pix_request(text):
            return AgentDecision(
                reply=(
                    "O Pix é à vista. Parcelamos somente no cartão de crédito, "
                    "em até 18x na máquina física. Você pode dar uma entrada no Pix "
                    "e parcelar o restante no cartão."
                ),
                confidence="high",
            )
        if _is_card_limit_objection(text):
            return AgentDecision(
                reply=(
                    "Entendi 😊 Você pode dividir o pagamento entre cartões de crédito "
                    "ou dar uma entrada no Pix e parcelar o saldo no cartão, em até 18x. "
                    "Se quiser simular com entrada, me diga quanto consegue dar no Pix."
                ),
                confidence="high",
            )
        if re.search(
            r"\b(?:nao quero(?: receber)? mais|pare de (?:enviar|mandar)|"
            r"nao (?:precisa|mande|envie)(?: (?:de|enviar|mandar))? mais) (?:fotos?|imagens?)\b",
            normalized_text,
        ):
            return AgentDecision(reply="Tudo bem. Não vou enviar mais fotos.", confidence="high")

        photographed_product = _recent_photographed_product(history)
        if re.search(
            r"\b(?:ver|conferir|olhar) (?:(?:o|esse|este) )?(?:iphone|aparelho|celular) "
            r"(?:pessoalmente )?antes de (?:pagar|fazer o pix)\b",
            normalized_text,
        ):
            device = "o aparelho das fotos" if photographed_product else "o aparelho"
            reopening = (
                " Estamos em recesso e voltamos a atender presencialmente em 04/01/2027 às 9h."
                if _office_recess() else ""
            )
            inspection = (
                f"No escritório, com horário marcado, você pode ver {device} antes de pagar."
                f"{reopening} {DELIVERY_PIX}"
            )
            visit = self._try_visit_scheduling(text, history)
            if visit:
                return visit.model_copy(update={"reply": f"{visit.reply}\n\n{inspection}"})
            return AgentDecision(reply=inspection, confidence="high")
        if photographed_product and re.fullmatch(
            r"(?:misericordia[,! ]+)?nao para mais[.!?]*", normalized_text
        ):
            return AgentDecision(
                reply="Desculpa pelos envios repetidos. Vou parar por aqui.",
                confidence="high",
            )
        if _is_screen_size_question(text) and not _is_explicit_photo_request(text):
            product = photographed_product or _product_context_query(text, history)
            models = _iphone_models_without_screen_size(text) or _iphone_models_without_screen_size(
                product
            )
            if models == ((14, "pro"),):
                return AgentDecision(
                    reply="O iPhone 14 Pro tem tela de 6,1 polegadas na diagonal.",
                    confidence="high",
                )
        if photographed_product and re.fullmatch(
            r"(?:ainda )?(?:(?:esta|ta) )?disponivel[.!?]*", normalized_text
        ):
            models = _requested_iphone_model_keys(photographed_product)
            latest_model = next(
                (
                    models
                    for entry in reversed(history or [])
                    if entry.get("role") == "user"
                    and (models := _iphone_models_without_screen_size(entry.get("content", "")))
                ),
                (),
            )
            if not latest_model or latest_model == models:
                quote = await self._try_product_availability(
                    f"Tem {photographed_product} disponível em estoque?",
                    offer_other_models=False,
                )
                if quote is not None:
                    return protect_customer_decision(quote)
        if re.search(
            r"\b(?:e esse|e essa|e o mesmo|e a mesma)\b[^.!?]*"
            r"\b(?:pedi (?:a |as )?fotos?|ja me (?:mandou|enviou))\b",
            normalized_text,
        ) and not _is_photo_retry_request(text):
            items = list(getattr(self.cache, "items", []) or [])
            if photographed_product and all(
                selected and selected == sent
                for selected, sent in (
                    (
                        _requested_iphone_model_keys(text),
                        _requested_iphone_model_keys(photographed_product),
                    ),
                    (_requested_capacity_keys(text), _requested_capacity_keys(photographed_product)),
                    (
                        _requested_catalog_colors(text, items),
                        _requested_catalog_colors(photographed_product, items),
                    ),
                )
            ):
                return AgentDecision(
                    reply="Sim, é o mesmo aparelho das fotos que enviei.", confidence="high"
                )
            return AgentDecision(
                reply="Você pode me indicar a foto a que está se referindo? Assim confirmo a unidade.",
                confidence="medium",
            )
        salutation = standalone_greeting(text)
        if salutation:
            return AgentDecision(
                reply=f"{salutation.capitalize()}! 😊 Como posso te ajudar?",
                confidence="high",
            )
        if re.fullmatch(
            r"(?:ja )?comprei (?:um )?(?:iphone )?"
            r"(?:x[rs]?|se|\d{1,2}(?: pro max| pro| plus| mini)?) "
            r"(?:contigo|com voce|com voces|com vc) "
            r"(?:a|ha|faz) (?:uns|alguns|\d+) anos(?: atras)?(?: rs+)?[.!]*",
            normalized_text,
        ):
            return AgentDecision(
                reply="Que bom falar com você de novo! 😊 Como posso te ajudar hoje?",
                confidence="high",
            )
        catalog_query = None
        previous_reply = ""
        used_condition = re.fullmatch(
            r"(?:tudo (?:certo|bem)[,.!? ]+)?"
            r"(?:(?:gostaria de|queria|quero) saber )?"
            r"como sao os iphones(?: de voces)?[,.!? ]+"
            r"(?:usados|semi[ -]?novos)[.!?]*",
            normalized_text,
        )
        used_prices = re.fullmatch(
            r"(?:(?:oi|ola|opa|bom dia|boa tarde|boa noite)[,.!?\s]+)?"
            r"(?:(?:gostaria de|queria|quero) (?:saber |ver )?|"
            r"(?:me )?(?:manda|envia|passa) |quais (?:sao )?)?"
            r"(?:os? )?(?:precos?|valor(?:es)?) (?:de|dos) (?:iphones? )?"
            r"(?:semi[ -]?novos|usados)(?: disponiveis)?[.!?]*",
            normalized_text,
        )
        if used_condition or used_prices or re.fullmatch(
            r"(?:(?:oi|ola|opa)[,.!? ]+)?(?:tudo bem[,.!? ]+)?"
            r"(?:(?:(?:gostaria|queria) de|quero) saber se )?"
            r"(?:(?:voce|voces|vc|vcs|a loja) )?"
            r"(?:tem|teria|vende|vendem|possui|possuem|trabalham? com) "
            r"(?:alguns? |um )?(?:celular(?:es)?|aparelhos?|iphones?) "
            r"(?:usados?|semi[ -]?novos?)(?: disponive(?:l|is))?[.!?]*",
            normalized_text,
        ):
            catalog_query = "Quais iPhones seminovos estão disponíveis?"
        elif re.fullmatch(
            r"(?:preciso de|quero|estou procurando) (?:um|outro) iphone"
            r"(?: (?:semi\s*novo|lacrado))?[.!?]*",
            normalized_text,
        ):
            condition = (
                " seminovo"
                if _has_seminovo_reference(normalized_text)
                else " lacrado"
                if _has_sealed_reference(normalized_text)
                else ""
            )
            catalog_query = f"Quais modelos de iPhone{condition} estão disponíveis?"
        elif more_iphones := re.fullmatch(
            r"(?:(?P<used>(?:tem|teria) mais (?:algum|outro) (?:iphone )?semi\s*novo)"
            r"|(?:(?:queria|gostaria de|quero) saber )?"
            r"quais mais (?:voce |voces |vc |vcs )?tem)[.!?]*",
            normalized_text,
        ):
            previous_reply = next(
                (
                    entry.get("content", "")
                    for entry in reversed(history or [])
                    if entry.get("role") == "assistant"
                ),
                "",
            )
            previous_context = _normalize(previous_reply)
            if (
                re.search(r"\biphone\b", previous_context)
                and _has_seminovo_reference(previous_context)
                and (more_iphones["used"] or not _has_sealed_reference(previous_context))
            ):
                catalog_query = "Quais iPhones seminovos estão disponíveis?"
        if catalog_query and not trade_in_em_andamento(history):
            decision = await self._try_available_products(catalog_query)
            if decision and previous_reply:
                stock_section = decision.reply.partition("\n\n")[2]
                if stock_section and stock_section in previous_reply.split("\n\n"):
                    return AgentDecision(
                        reply="No momento, esses são todos os iPhones seminovos disponíveis.",
                        confidence="high",
                    )
            if decision and used_condition:
                warranty = self.faq.get("garantia_seminovos")
                if warranty:
                    decision = decision.model_copy(update={"reply": f"{warranty}\n\n{decision.reply}"})
            return protect_customer_decision(
                decision
                or AgentDecision(
                    reply="Não consegui confirmar a lista de iPhones agora.",
                    confidence="medium",
                )
            )
        # Resolve shorthand before the generic catalog and semantic routes.
        stock_model = re.fullmatch(
            r"qual (?:o )?(?:iphone )?"
            r"(?P<model>1[1-9](?: e| pro max| pro| plus| mini| air)?) "
            r"(?:(?:voce|voces|vc|vcs) )?tem disponivel[.!?]*",
            normalized_text,
        )
        if stock_model:
            query = f"Tem iPhone {stock_model['model']} disponível?"
            decision = await self._try_product_availability(query)
            return protect_customer_decision(
                decision
                or AgentDecision(
                    reply="Não consegui confirmar a disponibilidade desse modelo agora.",
                    confidence="medium",
                )
            )
        if re.fullmatch(
            r"[^?]*?\bposso (?:enviar|mandar|passar) "
            r"(?:(?:as|algumas) )?(?:especificacoes|caracteristicas) "
            r"do iphone"
            r"(?: que (?:eu )?(?:estou procurando|procuro|quero))?"
            r"[.!?]*(?: pode ser[.!?]*)?",
            normalized_text,
        ):
            return AgentDecision(
                reply=(
                    "Claro, pode mandar as especificações do iPhone que você procura! "
                    "Se já souber o modelo, a capacidade ou se prefere lacrado ou "
                    "seminovo, pode me dizer também. 😊"
                ),
                confidence="high",
            )

    if not image_description:
        from app.agent_handlers.payments import _try_percentage_entry

        percentage_reply = await _try_percentage_entry(self, text, history, quoted_offer)
        if percentage_reply is not None:
            return protect_customer_decision(percentage_reply)
    return None

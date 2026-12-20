from __future__ import annotations

from datetime import datetime
import time
from zoneinfo import ZoneInfo

import pytest

import app.agent as agent_module
from app.adapters.catalog_cache import StoreCatalogCache
from app.agent import AgentService
from app.agent_rules.store import _is_delivery_or_pickup_request, _is_delivery_payment_question
from app.config import Settings
from app.faq import FAQStore
from app.schemas import InventoryItem


class EmptyMercadoClient:
    async def fetch_all_inventory(self):
        return []


def build_agent(tmp_path):
    settings = Settings(
        mercado_cache_ttl_seconds=60,
        faq_path="data/faq.yaml",
    )
    cache = StoreCatalogCache(
        EmptyMercadoClient(),
        settings,
        cache_path=tmp_path / "inventory.json",
    )
    cache.items = [
        InventoryItem(
            external_id="iphone-13-pro-max-256",
            name="iPhone 13 Pro Max",
            category="Celular",
            capacity="256GB",
            color="Verde Alpino",
            condition="SEMINOVO",
            availability="Disponivel para venda",
            quantity=1,
            price_brl=3160.0,
            battery_health=90,
            search_text="iphone 13 pro max 256gb verde alpino seminovo",
        )
    ]
    cache.last_refresh = time.time()
    return AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)


PRODUCT_CONTEXT = (
    "No momento, temos somente essa opção disponível: iPhone 13 Pro Max 256GB "
    "Verde Alpino, seminovo, com 90% de bateria, por R$ 3.160,00. 😊"
)


def test_ready_stock_phrase_does_not_count_as_a_shipping_request():
    assert not _is_delivery_or_pickup_request("Preciso a pronta entrega mesmo")
    assert _is_delivery_or_pickup_request(
        "Tem iPhone 17e à pronta entrega? Vocês fazem entrega em Colombo?"
    )


def test_installment_simulation_does_not_hide_an_explicit_shipping_question():
    assert _is_delivery_payment_question(
        "Pode me enviar a simulação do parcelado? Vocês enviam o iPhone por Sedex?"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("in_stock", [True, False])
@pytest.mark.parametrize("separator", ["? E ", " e "])
async def test_model_availability_and_delivery_to_colombo(tmp_path, in_stock, separator):
    agent = build_agent(tmp_path)
    if in_stock:
        agent.cache.items.append(
            agent.cache.items[0].model_copy(
                update={
                    "external_id": "iphone-15-pro-max-256",
                    "name": "iPhone 15 Pro Max",
                    "search_text": "iphone 15 pro max 256gb verde alpino seminovo",
                }
            )
        )
    decision = await agent.respond(
        f"Oi tudo bem? Tenho interesse no 15 pro Max, vcs tem disponível ainda{separator}"
        "se faz entrega na região de Colombo?"
    )

    assert "Colombo" in decision.reply
    assert "iPhone 15 Pro Max" in decision.reply
    assert "bairro ou CEP" in decision.reply
    assert "iPhone 13 Pro Max" not in decision.reply
    assert ("iphone-15-pro-max-256" in decision.product_references) == in_stock
    if not in_stock:
        assert "não localizei" in decision.reply.lower()


@pytest.mark.asyncio
async def test_same_day_dispatch_after_delivery_question(tmp_path):
    agent = build_agent(tmp_path)
    history = [{"role": "assistant", "content": PRODUCT_CONTEXT}]
    first_question = "Preciso até a loja retirar ou vocês fazem entrega?"
    delivery = await agent.respond(first_question, history=history)
    assert "motoboy" in delivery.reply
    history.extend(
        [{"role": "user", "content": first_question}, {"role": "assistant", "content": delivery.reply}]
    )

    for question in (
        "Se eu comprasse o aparelho hoje e pagasse a vista, o aparelho seria entregue hoje?",
        "Então no caso eu teria que pagar hoje e o aparelho seria enviado outro dia "
        "de acordo com o despacho?",
    ):
        decision = await agent.respond(question, history=history)
        assert not decision.handoff
        assert "motoboy" in decision.reply
        assert "despachamos o aparelho no mesmo dia após a confirmação do pagamento" in decision.reply
        history.extend(
            [{"role": "user", "content": question}, {"role": "assistant", "content": decision.reply}]
        )


@pytest.mark.asyncio
async def test_sedex_timing_requires_quote(tmp_path):
    decision = await build_agent(tmp_path).respond("Por Sedex chega hoje?")

    assert "um atendente confirma a taxa e o prazo" in decision.reply
    assert "mesmo dia" not in decision.reply


@pytest.mark.asyncio
async def test_delivery_timing_keeps_sedex_context_unless_customer_changes_method(tmp_path):
    agent = build_agent(tmp_path)
    history = [
        {"role": "user", "content": "Sou de Londrina. Vocês enviam por Sedex?"},
        {"role": "assistant", "content": "Sim, para fora de Curitiba enviamos por Sedex."},
    ]
    decision = await agent.respond("Chega hoje?", history=history)
    assert "um atendente confirma a taxa e o prazo" in decision.reply
    assert "Sedex" in decision.reply
    assert "motoboy" not in decision.reply

    decision = await agent.respond("Por motoboy chega hoje?", history=history)
    assert "motoboy" in decision.reply
    assert "mesmo dia" in decision.reply


@pytest.mark.asyncio
async def test_payment_and_delivery_batch_answers_both_questions(tmp_path):
    agent = build_agent(tmp_path)

    decision = await agent.respond(
        "Fazem em qnts x?\n"
        "Fazem link de pagamento?\n"
        "E vocês entregam tbm? Ou pra retirada do na loja?",
        history=[{"role": "assistant", "content": PRODUCT_CONTEXT}],
    )

    reply = decision.reply
    assert decision.handoff is False
    assert "não aceitamos mais link de pagamento" in reply.lower()
    assert "simulação do parcelamento pelo link" not in reply.lower()
    assert "%" not in reply
    assert "Enviamos para Curitiba e região por motoboy" in reply
    assert "retirar pessoalmente em nosso escritório" in reply
    assert reply.index("retirar pessoalmente") < reply.index("Enviamos")


@pytest.mark.asyncio
async def test_delivery_followup_answers_without_handoff_after_payment_batch(tmp_path):
    agent = build_agent(tmp_path)

    decision = await agent.respond(
        "Com quem eu falo?\nVcs entregam?",
        history=[
            {"role": "user", "content": "Fazem link de pagamento?"},
            {
                "role": "assistant",
                "content": "Não aceitamos mais link de pagamento; aceitamos cartão na máquina física.",
            },
        ],
    )

    reply = decision.reply
    assert decision.handoff is False
    assert "Enviamos para Curitiba e região por motoboy" in reply
    assert "retirar pessoalmente em nosso escritório" not in reply


@pytest.mark.asyncio
async def test_delivery_and_pickup_question_after_product_context_uses_faq(tmp_path):
    agent = build_agent(tmp_path)

    decision = await agent.respond(
        "Gostaria de saber como funciona para retirada ou entrega",
        history=[
            {
                "role": "user",
                "content": "Gostaria de saber se esse ainda está disponível",
            },
            {
                "role": "assistant",
                "content": (
                    "Oii! Sim, ainda está disponível 😊 É um iPhone 12 seminovo, 64GB, "
                    "branco, com 86% de saúde da bateria, por R$ 1.300 à vista. "
                    "Acompanha cabo e fonte novos, homologados pela Anatel."
                ),
            },
            {"role": "user", "content": "Que bom, bem também"},
            {
                "role": "assistant",
                "content": (
                    "Que bom 😊 Se quiser, posso te enviar mais detalhes ou simular o "
                    "parcelamento desse iPhone 12 64GB."
                ),
            },
            {"role": "user", "content": "Seria a vista mesmo"},
            {
                "role": "assistant",
                "content": (
                    "Perfeito 😊 À vista fica R$ 1.300 no iPhone 12 64GB seminovo. "
                    "Aceitamos PIX, dinheiro ou cartão de débito, sem taxas."
                ),
            },
        ],
    )

    reply = decision.reply
    assert decision.handoff is False
    assert "Enviamos para Curitiba e região por motoboy" in reply
    assert "retirar pessoalmente em nosso escritório" in reply
    assert reply.index("retirar pessoalmente") < reply.index("Enviamos")
    assert "vou encaminhar suas dúvidas sobre esse aparelho" not in reply.lower()
    assert decision.handoff_reason is None


@pytest.mark.asyncio
async def test_asking_how_to_go_pick_up_selected_iphone_uses_pickup_faq(tmp_path):
    agent = build_agent(tmp_path)
    history = [
        {"role": "user", "content": "Quais opções de iPhone 15?"},
        {
            "role": "assistant",
            "content": (
                "Sim 😊 Encontrei estas opções de IPHONE 15 disponíveis:\n"
                "• IPHONE 15 — AZUL — 128GB — SEMINOVO — R$ 2.640,00 | Bat: 88%"
            ),
        },
    ]

    decision = await agent.respond(
        "esse mesmo, como funciona para ir buscar? talvez amanhã eu pegue ele",
        history=history,
    )

    assert decision.handoff is False
    assert "retirar pessoalmente em nosso escritório" in decision.reply
    assert "O pagamento é feito na hora da retirada" in decision.reply
    assert decision.handoff_reason is None


@pytest.mark.asyncio
async def test_owned_iphone_upgrade_is_not_misrouted_to_pickup(tmp_path):
    agent = build_agent(tmp_path)
    greeting_history = [
        {"role": "user", "content": "Olá boa tarde"},
        {"role": "assistant", "content": "Olá, boa tarde! Como posso te ajudar?"},
    ]
    upgrade_message = "Tenho um iPhone 15 e quero pegar o 17 ou o 18"

    assert not agent_module._is_delivery_or_pickup_request(
        upgrade_message,
        greeting_history,
    )

    first_decision = await agent.respond(upgrade_message, history=greeting_history)
    assert "retirada na loja" not in first_decision.reply.lower()

    entry_history = [
        *greeting_history,
        {"role": "user", "content": upgrade_message},
        {"role": "assistant", "content": first_decision.reply},
    ]
    entry_decision = await agent.respond(
        "Vocês aceitam o meu como entrada?",
        history=entry_history,
    )

    assert "Favor preencher lista de avaliação" in entry_decision.reply


@pytest.mark.asyncio
async def test_pickup_day_and_time_question_after_product_history_uses_store_hours(tmp_path):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        InventoryItem(
            external_id="iphone-17-256-sealed",
            name="iPhone 17",
            category="Celular",
            capacity="256GB",
            color="PRETO",
            condition="NOVO LACRADO",
            availability="Disponível para venda",
            quantity=1,
            price_brl=5600,
            search_text="iphone 17 preto 256gb celular novo lacrado",
        )
    ]
    agent.cache.last_refresh = time.time()
    history = [
        {"role": "user", "content": "Quais opções de iPhone 17 vocês têm?"},
        {
            "role": "assistant",
            "content": "O iPhone 17 256GB novo lacrado está disponível por R$ 5.600,00.",
        },
        {"role": "user", "content": "O pagamento é feito na retirada?"},
        {"role": "assistant", "content": "O pagamento é feito na hora da retirada."},
        {"role": "user", "content": "Perfeito"},
        {
            "role": "assistant",
            "content": (
                "Sobre a garantia: seminovos têm 90 dias; aparelhos novos lacrados "
                "têm 1 ano pela Apple."
            ),
        },
    ]
    pickup_question = "Pra retirar segunda depois das 17:30 tem como?"

    decision = await agent.respond(
        pickup_question,
        history=history,
    )

    reply = decision.reply.lower()
    assert decision.handoff is False
    assert "retirada no escritório é feita com horário marcado" in reply
    assert "segunda a sexta" in reply
    assert "09:00" in decision.reply
    assert "18:00" in decision.reply
    assert "17:30" in decision.reply
    assert "até o fechamento, às 18:00" in reply
    assert "confirmação de um atendente" in reply
    assert "iphone 17" not in reply
    assert "5.600" not in decision.reply

    followup = await agent.respond(
        "Perfeito, agenda pra mim por gentileza",
        history=[
            *history,
            {"role": "user", "content": pickup_question},
            {"role": "assistant", "content": decision.reply},
        ],
    )

    assert followup.handoff is True
    assert "confirmar" in followup.reply.lower()
    assert "Avenida Nossa Senhora da Luz, 1341" in followup.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("day", "hour", "question", "expected"),
    [
        (29, 14, "tem como pegar hj?", "Hoje não dá para retirar"),
        (
            29,
            14,
            "minha mae vai entra em contato\ncom vcs\npara pegar esse 12\ntem como pegar hj?",
            "Hoje não dá para retirar",
        ),
        (30, 14, "Dá para retirar hoje?", "mediante confirmação de um atendente"),
        (30, 18, "Consigo buscar hoje?", "Hoje não dá para retirar"),
    ],
)
async def test_same_day_pickup_after_installment_quote(
    tmp_path, monkeypatch, day, hour, question, expected
):
    now = datetime(2026, 11, day, hour, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    history = [
        {"role": "user", "content": "vcs tem o 12 branco"},
        {"role": "assistant", "content": "Temos o iPhone 12 branco 128 GB por R$ 1.300."},
        {"role": "user", "content": "no credito ficaria quanto"},
        {"role": "assistant", "content": "Para o iPhone 12 branco, 12x de R$ 126,04."},
    ]

    decision = await build_agent(tmp_path).respond(question, history=history)

    assert expected in decision.reply
    assert "09:00" in decision.reply
    assert "18:00" in decision.reply
    assert not decision.product_references
    assert "R$" not in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Pra retirar sábado depois das 17:30 tem como?", "No sábado, a loja fica fechada"),
        (
            "Pra retirar segunda depois das 18:30 tem como?",
            "18:30 fica no limite ou após o fechamento",
        ),
    ],
)
async def test_pickup_schedule_respects_store_closing_hours(tmp_path, text, expected, monkeypatch):
    monkeypatch.setattr("app.agent._store_now", lambda: datetime(2026, 11, 20, 10))
    decision = await build_agent(tmp_path).respond(text)

    assert decision.handoff is False
    assert expected.lower() in decision.reply.lower()


@pytest.mark.asyncio
async def test_mixed_product_condition_and_pickup_question_still_handoffs(tmp_path):
    agent = build_agent(tmp_path)

    decision = await agent.respond(
        "A bateria é original e como funciona a retirada?",
        history=[
            {
                "role": "assistant",
                "content": (
                    "O iPhone 13 Pro Max 256GB seminovo está disponível por R$ 3.160,00, "
                    "com 90% de bateria."
                ),
            }
        ],
    )

    assert decision.handoff is True
    assert "atendente" in decision.reply.lower()
    assert "dúvida" in decision.reply.lower()


@pytest.mark.asyncio
async def test_sealed_shipping_followup_requires_advance_payment(tmp_path):
    agent = build_agent(tmp_path)

    decision = await agent.respond(
        "Vocês conseguem me mandar?",
        history=[
            {
                "role": "user",
                "content": "Vocês vendem iPhone novo? Pronta entrega? Quais os valores?",
            },
            {
                "role": "assistant",
                "content": (
                    "Enviamos para Curitiba e região por motoboy. Para fora de Curitiba, "
                    "enviamos por Sedex. O pagamento deve ser antecipado antes do despacho."
                ),
            },
        ],
    )

    reply = decision.reply.lower()
    assert decision.handoff is False
    assert "enviamos para curitiba e região por motoboy" in reply
    assert "para fora de curitiba, enviamos por sedex" in reply
    assert "pagamento deve ser antecipado antes do despacho" in reply
    assert "hora da entrega" not in reply


@pytest.mark.asyncio
@pytest.mark.parametrize("question", ["Vcs tem celular usado?", "Vocês têm celulares seminovos?"])
async def test_generic_used_phone_question_lists_full_stock_after_store_question(
    tmp_path, question
):
    agent = build_agent(tmp_path)
    original = agent.cache.items[0]
    model_names = ("iPhone 17 Pro", "iPhone 17", "iPhone 16e", "iPhone 16 Pro Max", "iPhone 15")
    for name in model_names:
        agent.cache.items.append(
            original.model_copy(
                update={"external_id": name, "name": name, "search_text": f"{name} seminovo"}
            )
        )
    agent.cache.items.append(
        original.model_copy(
            update={
                "external_id": "sealed-phone",
                "name": "iPhone 17e",
                "condition": "LACRADO",
                "search_text": "iPhone 17e lacrado",
            }
        )
    )
    history = [
        {"role": "user", "content": "Bom dia"},
        {"role": "assistant", "content": "Bom dia! Como posso te ajudar?"},
        {"role": "user", "content": "Vcs tem loja?"},
        {"role": "assistant", "content": "Sim, temos loja física. Posso marcar uma visita?"},
        {"role": "user", "content": "Tô vendo ainda"},
    ]

    decision = await agent.respond(question, history=history)

    assert not decision.handoff
    assert "Seminovos disponíveis para venda:" in decision.reply
    for name in ("iPhone 13 Pro Max", *model_names):
        assert name in decision.reply.splitlines()
    assert "iPhone 17e" not in decision.reply


@pytest.mark.asyncio
async def test_used_iphone_list_request_beats_shipping_followup_history(tmp_path):
    agent = build_agent(tmp_path)

    decision = await agent.respond(
        "Consegue me enviar a lista de iphone usados?",
        history=[
            {
                "role": "assistant",
                "content": (
                    "Enviamos para Curitiba e região por motoboy. Para fora de Curitiba, "
                    "enviamos por Sedex. O pagamento deve ser antecipado antes do despacho."
                ),
            }
        ],
    )

    assert decision.handoff is False
    assert "Seminovos disponíveis para venda:" in decision.reply
    assert "iPhone 13 Pro Max" in decision.reply
    assert "R$ 3.160,00" in decision.reply
    assert "Taxa e prazo devem ser cotados" not in decision.reply


@pytest.mark.asyncio
async def test_delivery_fee_for_address_handoffs_instead_of_installment_rate_table(tmp_path):
    agent = build_agent(tmp_path)

    decision = await agent.respond(
        "Qual é o valor da taxa para a rua Luciano Piuzzi, 620, pinheirinho?",
        history=[
            {
                "role": "assistant",
                "content": (
                    "Sim, temos 1 iPhone 13 Pro seminovo disponível para venda:\n"
                    "• 256GB, dourado, bateria 96% — R$ 2.470\n"
                    "Não consigo reservar ou separar o aparelho.\n"
                    "Qual horário você gostaria de solicitar para sua visita hoje?"
                ),
            },
            {"role": "user", "content": "Vocês fazem entrega?"},
            {
                "role": "assistant",
                "content": (
                    "Enviamos para Curitiba e região por motoboy.\n"
                    "Para fora de Curitiba, enviamos por Sedex. O pagamento deve ser "
                    "antecipado antes do despacho. Taxa e prazo devem ser cotados com um "
                    "atendente."
                ),
            },
        ],
    )

    assert decision.handoff is True
    assert decision.reply == (
        "Vou encaminhar sua mensagem para um atendente confirmar a taxa e o prazo de entrega. "
        "Para entregas, aceitamos somente Pix antecipado."
    )
    assert decision.handoff_reason == "Taxa e prazo de entrega precisam ser cotados com um atendente"
    assert "parcelamento" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_delivery_policy_is_normal_after_temporary_trip_mode(tmp_path, monkeypatch):
    current = datetime(2026, 9, 9, 10, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: current)
    agent = build_agent(tmp_path)

    decision = await agent.respond("Vocês entregam por motoboy?")

    assert decision.handoff is False
    assert "Enviamos para Curitiba e região por motoboy" in decision.reply
    assert "Durante a viagem" not in decision.reply
    assert "10/09/2026" not in decision.reply

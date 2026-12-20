from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import app.agent as agent_module
from test_visit_scheduling import build_agent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("today", "question", "date_label"),
    [
        ((2026, 11, 23), "Posso passar aí no Natal dia 25 às 10h?", "25/12/2026"),
        ((2026, 11, 23), "Posso passar aí dia 1 de Ano Novo às 10h?", "01/01/2027"),
        ((2026, 12, 24), "A loja está aberta hoje?", "24/12/2026"),
        ((2026, 12, 24), "Amanhã vocês estão atendendo?", "25/12/2026"),
        ((2026, 12, 28), "Posso passar aí dia 31/12 às 10h?", "31/12/2026"),
        ((2026, 12, 28), "Posso passar aí sexta-feira às 10h?", "01/01/2027"),
        ((2026, 12, 23), "Posso retirar amanhã às 10h?", "24/12/2026"),
        ((2026, 12, 23), "Posso retirar no dia 24/12?", "24/12/2026"),
        ((2026, 12, 23), "Posso buscar no Natal às 10h?", "25/12/2026"),
        ((2026, 12, 31), "Posso retirar hoje?", "31/12/2026"),
        ((2026, 12, 27), "Vocês abrem em 01/01?", "01/01/2027"),
    ],
)
async def test_special_closure_does_not_offer_visit_or_pickup(
    tmp_path, monkeypatch, today, question, date_label
):
    now = datetime(*today, 10, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    decision = await build_agent(tmp_path).respond(question)

    assert date_label in decision.reply
    assert "fechada" in decision.reply.lower()
    assert "encaminhar" not in decision.reply.lower()
    assert not decision.handoff


@pytest.mark.asyncio
@pytest.mark.parametrize("today", [(2026, 12, 21), (2027, 1, 4), (2027, 12, 24)])
async def test_normal_weekday_hours_are_unchanged(tmp_path, monkeypatch, today):
    now = datetime(*today, 10, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    decision = await build_agent(tmp_path).respond("A loja está aberta hoje?")

    assert "Atendemos hoje das 09:00 às 18:00" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "expected", "excluded", "handoff"),
    [
        ("Posso passar aí depois do Natal dia 28 às 10h?", "28/12/2026", "25/12", False),
        ("Posso passar aí segunda-feira depois do Natal às 10h?", "28/12/2026", "25/12", False),
        (
            "Posso buscar dia 24/12 às 10h? Ou posso buscar dia 28/12 às 10h?",
            "28/12/2026", "24/12", False,
        ),
        (
            "Posso buscar dia 28/12 às 10h? Ou posso buscar dia 24/12 às 10h?",
            "24/12/2026", "dentro do expediente", False,
        ),
        ("Posso buscar dia 28/12 ou dia 24/12?", "24/12/2026", "28/12", False),
        ("Como funciona o pagamento por Pix dia 24/12?", "Aceitamos PIX", "fechada", False),
        ("A loja funciona dia 24/12?", "24/12/2026", "Aceitamos PIX", False),
        ("Posso passar aí dia 24/12 às 10h?", "fechada na quinta-feira", "no quinta", False),
        ("Posso passar aí dia 25/12 às 10h?", "fechada na sexta-feira", "no sexta", False),
    ],
)
async def test_year_end_request_priority(tmp_path, monkeypatch, question, expected, excluded, handoff):
    now = datetime(2026, 12, 23, 10, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    decision = await build_agent(tmp_path).respond(question)

    assert expected in decision.reply
    assert excluded not in decision.reply
    assert decision.handoff is handoff


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "date_label"),
    [
        ("Posso retirar dia 24/12 às 10h? Vou pagar dia 28/12.", "24/12/2026"),
        ("O escritório funciona quinta-feira dia 24/12?", "24/12/2026"),
        ("Posso passar aí na sexta-feira de Natal às 10h?", "25/12/2026"),
    ],
)
async def test_closure_with_additional_context(tmp_path, monkeypatch, question, date_label):
    now = datetime(2026, 12, 15, 10, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    decision = await build_agent(tmp_path).respond(question)

    assert date_label in decision.reply
    assert "fechada" in decision.reply
    assert not decision.handoff


@pytest.mark.asyncio
@pytest.mark.parametrize("day", range(13))
async def test_recess_every_day(tmp_path, monkeypatch, day):
    from datetime import timedelta
    now = datetime(2026, 12, 22, 10, tzinfo=ZoneInfo("America/Sao_Paulo")) + timedelta(days=day)
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    decision = await build_agent(tmp_path).respond("Posso retirar hoje?")
    assert "04/01/2027" in decision.reply and "motoboy" in decision.reply
    assert "somente Pix" in decision.reply and not decision.handoff


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "expected", "handoff"), [
    ("Posso ir aí dia 5 de janeiro às 14h?", "05/01/2027", True),
    ("Posso retirar dia 05/01 às 14h?", "05/01/2027", True),
    ("Posso agendar para 04/01 às 8h?", "9h", False),
    ("Posso retirar dia 05/01 às 8h?", "fora do expediente", False),
    ("Posso retirar dia 05/01 às 20h?", "fora do expediente", False),
    ("Posso retirar dia 05/01 às 18h?", "fora do expediente", False),
    ("Posso retirar dia 05/01 às 9h?", "09:00", True),
    ("Pode guardar esse aparelho até janeiro?", "sem garantir", False),
    ("Quero registrar meu interesse", "sem reserva", True),
    ("Quero comprar agora", "motoboy", False),
    ("Quando vocês voltam?", "04/01/2027", False),
    ("Quando volta o atendimento presencial?", "04/01/2027", False),
    ("Vocês abrem no dia 04/01?", "09:00 às 18:00", False),
    ("Posso ir aí dia 22/12?", "22/12/2026", False),
    ("Pode me mandar o link pra pagar?", "Não aceitamos mais link", False),
    ("Faz entrega em 12x?", "somente presencialmente", False),
])
async def test_recess_sales(tmp_path, monkeypatch, question, expected, handoff):
    monkeypatch.setattr(agent_module, "_store_now", lambda: datetime(2026, 12, 23, 10))
    decision = await build_agent(tmp_path).respond(question)
    assert expected in decision.reply
    assert decision.handoff is handoff


@pytest.mark.asyncio
@pytest.mark.parametrize("today", [(2026, 12, 21), (2026, 12, 23), (2027, 1, 4)])
async def test_pix_is_permanent(tmp_path, monkeypatch, today):
    monkeypatch.setattr(agent_module, "_store_now", lambda: datetime(*today, 10))
    agent = build_agent(tmp_path)
    for question in ("Consegue entregar parcelado?", "Tem maquininha na entrega?", "Me manda um link de pagamento"):
        answer = (await agent.respond(question)).reply.lower()
        assert "somente pix" in answer or "exclusivamente por pix" in answer
        assert "presencialmente" in answer
        assert "sedex.," not in answer
    first = await agent.respond("Vocês entregam?")
    followup = await agent.respond("E no cartão?", history=[{"role": "assistant", "content": first.reply}])
    assert "somente pix" in followup.reply.lower()


@pytest.mark.asyncio
async def test_recess_notice_persists(tmp_path, monkeypatch):
    from app.storage.database import Repository, build_engine
    from app.agent_rules.store import RECESS_NOTICE
    from test_photo_delivery import _ZapiStub, MessageProcessor, Settings, IncomingMessage

    repo = Repository(build_engine(f"sqlite:///{tmp_path / 'test.db'}"))
    repo.initialize()
    zapi = _ZapiStub()
    processor = MessageProcessor(Settings(), repo, zapi, agent=None)
    phone = "5541999999999"
    repo.get_or_create_conversation(phone, "Teste")
    for i, (year, month, day, hour) in enumerate([
        (2026, 12, 21, 17), (2026, 12, 22, 0), (2026, 12, 30, 10),
        (2027, 1, 4, 8), (2027, 1, 4, 9),
    ]):
        now = datetime(year, month, day, hour)
        monkeypatch.setattr(agent_module, "_store_now", lambda: now)
        assert agent_module._office_recess() == (i in (1, 2, 3))
        incoming = IncomingMessage(event_id=str(i), message_id=str(i), phone=phone, kind="text", text="Oi")
        await processor._send_customer(incoming, "Olá!")
        assert (RECESS_NOTICE in zapi.text_calls[-1]["message"]) == (i == 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "expected", "handoff"), [
    ("E dia 05/01 às 14h?", "05/01/2027", True),
    ("82520-060", "taxa e o prazo", True),
    ("Então quero por motoboy", "Pix", False),
    ("Posso retirar dia 05/01?", "05/01/2027", False),
])
async def test_switch_from_closed_visit(tmp_path, monkeypatch, question, expected, handoff):
    monkeypatch.setattr(agent_module, "_store_now", lambda: datetime(2026, 12, 23, 10))
    agent = build_agent(tmp_path)
    first = await agent.respond("Posso ir aí dia 29?")
    history = [
        {"role": "user", "content": "Posso ir aí dia 29?"},
        {"role": "assistant", "content": first.reply},
    ]
    decision = await agent.respond(question, history=history)
    assert expected in decision.reply
    assert decision.handoff is handoff

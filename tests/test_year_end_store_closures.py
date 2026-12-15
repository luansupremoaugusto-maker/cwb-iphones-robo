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
@pytest.mark.parametrize("today", [(2026, 12, 28), (2027, 1, 4), (2027, 12, 24)])
async def test_normal_weekday_hours_are_unchanged(tmp_path, monkeypatch, today):
    now = datetime(*today, 10, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    decision = await build_agent(tmp_path).respond("A loja está aberta hoje?")

    assert "Atendemos hoje das 09:00 às 18:00" in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "expected", "excluded", "handoff"),
    [
        ("Posso passar aí depois do Natal dia 28 às 10h?", "28/12/2026", "25/12", True),
        ("Posso passar aí segunda-feira depois do Natal às 10h?", "28/12/2026", "25/12", True),
        (
            "Posso buscar dia 24/12 às 10h? Ou posso buscar dia 28/12 às 10h?",
            "dentro do expediente", "24/12", False,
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

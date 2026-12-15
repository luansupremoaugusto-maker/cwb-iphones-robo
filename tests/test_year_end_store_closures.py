from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import app.agent as agent_module
from test_visit_scheduling import build_agent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("today", "question", "date_label"),
    [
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

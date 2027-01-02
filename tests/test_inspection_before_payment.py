from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import app.agent as agent_module
from test_visit_scheduling import build_agent


@pytest.mark.asyncio
async def test_inspection_after_photo_in_recess(tmp_path, monkeypatch):
    now = datetime(2026, 12, 27, 20, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    history = [
        {"role": "user", "content": "Tem foto do iPhone 13 Pro Max?"},
        {"role": "assistant", "content": "Claro! Seguem as fotos do iPhone 13 Pro Max 512 GB grafite."},
        {"role": "user", "content": "Quanto à vista?"},
        {"role": "assistant", "content": "O preço à vista é R$ 3.270."},
        {"role": "user", "content": "Abrem amanhã?"},
        {"role": "assistant", "content": "Voltamos em 04/01/2027 às 9h. Entrega só com Pix antecipado."},
    ]
    decision = await build_agent(tmp_path).respond(
        "Não tem nenhum jeito de ver o iPhone antes de pagar?", history=history
    )

    assert "antes de pagar" in decision.reply
    assert "fotos" in decision.reply
    assert "04/01/2027 às 9h" in decision.reply
    assert "horário marcado" in decision.reply
    assert "Pix antecipado" in decision.reply
    assert not decision.handoff


@pytest.mark.asyncio
async def test_inspection_after_reopening_without_photo(tmp_path, monkeypatch):
    now = datetime(2027, 1, 4, 9, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    decision = await build_agent(tmp_path).respond("Posso conferir o aparelho antes de pagar?")
    assert "horário marcado" in decision.reply
    assert "recesso" not in decision.reply
    assert "fotos" not in decision.reply
    assert not decision.handoff


@pytest.mark.asyncio
async def test_inspection_with_scheduling(tmp_path, monkeypatch):
    now = datetime(2027, 1, 4, 9, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    decision = await build_agent(tmp_path).respond(
        "Posso agendar amanhã às 10h para ver o aparelho antes de pagar?"
    )
    assert decision.handoff, decision.reply
    assert "05/01" in decision.reply
    assert "antes de pagar" in decision.reply

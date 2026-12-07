from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import app.agent as agent_module
from test_delivery_pickup import build_agent


QUOTE_HISTORY = [
    {"role": "user", "content": "Tem iPhone 14 Pro 256 preto?"},
    {
        "role": "assistant",
        "content": "Temos um iPhone 14 Pro 256 GB Preto Espacial, seminovo, por R$ 3.180,00.",
    },
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "question,history",
    [
        ("Posso buscar agora ?", QUOTE_HISTORY),
        ("Dá pra ir retirar o aparelho agora mesmo?", []),
        ("Consigo pegar hoje?", QUOTE_HISTORY),
    ],
)
async def test_saturday_immediate_pickup_stays_with_bot(tmp_path, monkeypatch, question, history):
    now = datetime(2026, 12, 5, 13, 48, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)

    decision = await build_agent(tmp_path).respond(question, history=history)

    assert not decision.handoff
    assert "escritório está fechado" in decision.reply
    assert "Sábados" in decision.reply
    assert "próximo dia útil" in decision.reply
    assert "atendente" not in decision.reply.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "hour,expected",
    [(8, "abre às 09:00"), (13, "mediante confirmação"), (18, "próximo dia útil")],
)
async def test_weekday_immediate_pickup_uses_actual_hours(tmp_path, monkeypatch, hour, expected):
    now = datetime(2026, 12, 7, hour, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)

    decision = await build_agent(tmp_path).respond("Posso buscar agora ?", history=QUOTE_HISTORY)

    assert not decision.handoff
    assert expected in decision.reply

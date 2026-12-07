from datetime import datetime
import time
from zoneinfo import ZoneInfo

import pytest

import app.agent as agent_module
from app.adapters.catalog_cache import StoreCatalogCache
from app.agent import AgentService
from app.config import Settings
from app.faq import FAQStore
from app.schemas import InventoryItem


class EmptyInventory:
    async def fetch_all_inventory(self):
        return []


@pytest.fixture
def agent(tmp_path, monkeypatch):
    now = datetime(2026, 12, 2, 16, 7, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(agent_module, "_store_now", lambda: now)
    settings = Settings(faq_path="data/faq.yaml")
    cache = StoreCatalogCache(EmptyInventory(), settings, cache_path=tmp_path / "stock.json")
    return AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)


TODAY = {"role": "assistant", "content": "Podemos marcar sua visita para hoje. Qual horário fica melhor?"}


@pytest.mark.asyncio
async def test_declined_today_and_batch_of_future_alternatives_uses_friday(agent):
    decision = await agent.respond(
        "Hoje não consigo passar\nTalvez semana que vem\nou sexta-feira",
        history=[TODAY],
    )
    assert "sexta-feira, 04/12/2026" in decision.reply
    assert "02/12/2026" not in decision.reply
    assert not decision.handoff


@pytest.mark.asyncio
async def test_only_next_week_asks_day_instead_of_reoffering_today(agent):
    decision = await agent.respond("Hoje não posso ir, mas semana que vem consigo.", history=[TODAY])
    assert "semana que vem" in decision.reply.lower()
    assert "qual dia" in decision.reply.lower()
    assert "02/12/2026" not in decision.reply
    assert not decision.handoff


@pytest.mark.asyncio
async def test_only_decline_drops_the_previous_offer(agent):
    decision = await agent.respond("Hoje eu não consigo ir", history=[TODAY])
    assert "qual dia" in decision.reply.lower()
    assert "para hoje" not in decision.reply.lower()
    assert not decision.handoff


@pytest.mark.asyncio
async def test_client_correction_does_not_accept_today_again(agent):
    decision = await agent.respond("Dia 02 é hoje", history=[
        TODAY,
        {"role": "user", "content": "Hoje não dá. Ou sexta-feira?"},
        TODAY,
    ])
    assert "sexta-feira, 04/12/2026" in decision.reply
    assert "visita para hoje" not in decision.reply.lower()
    assert not decision.handoff


@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "date_label"), [
    ("Posso marcar a visita dia 05?", "sábado, 05/12/2026"),
    ("Dia 05 às 10h, pode ser?", "sábado, 05/12/2026"),
])
async def test_day_without_month_respects_closed_saturday(agent, message, date_label):
    decision = await agent.respond(message, history=[TODAY])
    assert date_label in decision.reply
    assert "fechada" in decision.reply.lower()
    assert "qual dia" in decision.reply.lower()
    assert not decision.handoff


@pytest.mark.asyncio
async def test_available_day_and_hour_are_sent_for_human_confirmation(agent):
    decision = await agent.respond("Pode marcar dia 04 às 14h?", history=[TODAY])
    assert "sexta-feira, 04/12/2026" in decision.reply
    assert "14:00" in decision.reply
    assert "atendente confirmar" in decision.reply
    assert decision.handoff


@pytest.mark.asyncio
async def test_friday_after_negating_friday_stays_rejected(agent):
    decision = await agent.respond("Na sexta não consigo ir; pode ser segunda?", history=[TODAY])
    assert "segunda-feira, 07/12/2026" in decision.reply
    assert "sexta-feira, 04/12/2026" not in decision.reply


@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "explicit_list"), [
    ("Quero sim\ne o iPhone Pro Max qual tá o valor?", False),
    ("Me manda a lista de iPhone Pro Max com preço", True),
])
async def test_pro_max_quote_scope(agent, message, explicit_list):
    agent.cache.items = [
        InventoryItem(external_id=str(generation), name=f"iPhone {generation} Pro Max",
                      category="Celular", source="mercado_phone", condition="seminovo",
                      availability="Disponível para venda", capacity="256 GB",
                      quantity=1, price_brl=price,
                      search_text=f"iphone {generation} pro max 256 gb seminovo")
        for generation, price in ((13, 2900), (14, 3600), (15, 4100))
    ]
    agent.cache.last_refresh = time.time()
    decision = await agent.respond(message, history=[
        {"role": "user", "content": "Gostaria de saber do iPhone 14."},
        {"role": "assistant", "content": "Temos iPhone 14 seminovo 128 GB por R$ 2.160."},
    ])
    assert "R$ 3.600,00" in decision.reply
    if not explicit_list:
        assert decision.product_references == ["14"]
        assert "lista completa" not in decision.reply.lower()
    else:
        assert "R$ 2.900,00" in decision.reply
        assert "R$ 4.100,00" in decision.reply


@pytest.mark.asyncio
async def test_declined_day_with_comma_is_not_offered_again(agent):
    decision = await agent.respond("Hoje, não consigo ir.", history=[TODAY])
    assert "qual dia" in decision.reply.lower()
    assert "para hoje" not in decision.reply.lower()


@pytest.mark.asyncio
async def test_time_without_day_cannot_reuse_an_offer_the_customer_declined(agent):
    decision = await agent.respond("Às 15h", history=[
        TODAY,
        {"role": "user", "content": "Hoje não consigo ir."},
        {"role": "assistant", "content": "Qual dia e horário ficam melhores para você?"},
    ])
    assert "qual dia" in decision.reply.lower()
    assert "para hoje" not in decision.reply.lower()
    assert not decision.handoff


@pytest.mark.asyncio
async def test_tomorrow_mention_does_not_replace_the_later_friday_option(agent):
    decision = await agent.respond("Amanhã ou sexta?", history=[TODAY])
    assert "sexta-feira, 04/12/2026" in decision.reply
    assert not decision.handoff

@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "handoff"), [
    ("Segunda, mas não no primeiro horário", False),
    ("Segunda, no primeiro horário", True),
    ("Segunda, não no primeiro horário. Pode ser às 14h?", True),
])
async def test_first_slot_respects_customer_preference(agent, message, handoff):
    decision = await agent.respond(message, history=[TODAY])
    assert "segunda-feira, 07/12/2026" in decision.reply
    assert bool(decision.handoff) == handoff
    if handoff:
        assert ("09:00" in decision.reply) == ("não" not in message)
    if "14h" in message:
        assert "14:00" in decision.reply

@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "expected"), [
    ("Posso agendar na próxima semana, sexta-feira às 10h?", "sexta-feira, 11/12/2026, às 10:00"),
    ("Posso agendar sexta às 14h, não posso antes.", "sexta-feira, 04/12/2026, às 14:00"),
])
async def test_visit_keeps_date_and_time_across_qualifiers(agent, message, expected):
    decision = await agent.respond(message, history=[TODAY])
    assert expected in decision.reply
    assert decision.handoff

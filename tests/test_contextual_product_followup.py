import re
import time

import pytest

from app.adapters.catalog_cache import StoreCatalogCache
from app.agent import AgentService
from app.config import Settings
from app.faq import FAQStore
from app.schemas import InventoryItem


class EmptyMercadoClient:
    async def fetch_all_inventory(self):
        return []


@pytest.mark.asyncio
async def test_installments_photos_screen_and_stock_keep_the_same_product(tmp_path):
    settings = Settings(mercado_cache_ttl_seconds=60)
    cache = StoreCatalogCache(EmptyMercadoClient(), settings, cache_path=tmp_path / "stock.json")
    item = InventoryItem(
        external_id="silver",
        name="IPHONE 14 PRO",
        category="Celular",
        capacity="256GB",
        color="PRATEADO",
        colors="PRATEADO",
        condition="SEMINOVO",
        availability="Disponível para venda",
        quantity=1,
        price_brl=2900,
        battery_health=100,
        search_text="iphone 14 pro 256gb prateado seminovo celular",
        photo_urls=["https://photos.example/silver.jpg"],
    )
    cache.items = [
        item,
        item.model_copy(update={
            "external_id": "black", "color": "PRETO ESPACIAL", "colors": "PRETO ESPACIAL",
            "price_brl": 3210, "search_text": "iphone 14 pro 256gb preto espacial seminovo",
            "photo_urls": ["https://photos.example/black.jpg"],
        }),
    ]
    cache.last_refresh = time.time()
    agent = AgentService(cache, FAQStore(settings.faq_file), settings, offline=True)
    history = [
        {"role": "user", "content": (
            "Legenda da imagem: Faz em quantas vezes sem juros?\n"
            "Descricao visual da imagem recebida: anúncio iPhone 14 Pro 256GB prateado "
            "seminovo por R$ 2.900,00"
        )},
        {"role": "assistant", "content": "Não há parcelamento sem juros no cartão."},
    ]

    async def turn(text):
        decision = await agent.respond(text, history=history)
        history.extend([
            {"role": "user", "content": text},
            {"role": "assistant", "content": decision.reply},
        ])
        return decision

    installments = await turn("Consegue me passar quanto ficaria em 2x, 3x e 4x?")
    photos = await turn("Tem mais fotos/vídeos desse modelo?")
    screen = await turn("Tela 6,1 polegadas, certo?")
    complaint = await turn("Misericórdia, não para mais")
    explicit_screen = await turn("Gostaria de saber se a tela do 14 pro prateado/branco é 6,1 polegadas?")
    availability = await turn("Ainda está disponível?")
    confirmation = await turn(
        "IPHONE 14 PRO PRATEADO - 256GB - SEMINOVO — R$ 2.900,00 | Bat: 100%\n"
        "Não é esse que eu pedi foto agora, que você já me mandou?"
    )
    stop = await turn("Tá bom, eu não quero mais fotos")

    assert re.findall(r"(?m)^(\d+)x de ", installments.reply) == [str(count) for count in range(1, 19)]
    assert photos.image_urls == item.photo_urls
    assert not screen.image_urls and "6,1 polegadas" in screen.reply
    assert not complaint.image_urls and "envios repetidos" in complaint.reply
    assert not explicit_screen.image_urls and "6,1 polegadas" in explicit_screen.reply
    assert "R$ 2.900,00" in availability.reply
    assert "prateado" in availability.reply.lower()
    assert "não localizei" not in availability.reply.lower()
    assert "R$ 3.210,00" not in availability.reply
    assert not confirmation.image_urls and "mesmo aparelho" in confirmation.reply
    assert not stop.image_urls and "mais fotos" in stop.reply

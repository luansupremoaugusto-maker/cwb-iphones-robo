import pytest

from app.schemas import InventoryItem
from test_product_model_guard import build_agent


def stock_item(product_id, model, capacity, battery, price):
    return InventoryItem(
        external_id=product_id,
        name=model,
        category="Celular",
        capacity=capacity,
        color="PRETO ESPACIAL",
        source="mercado_phone",
        condition="SEMINOVO",
        availability="Disponível para venda",
        quantity=1,
        price_brl=price,
        battery_health=battery,
        search_text=f"{model} {capacity} preto espacial bateria {battery}% seminovo",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("has_exact_match", [True, False])
@pytest.mark.parametrize("batched_preferences", [True, False])
async def test_storage_and_battery_preferences_follow_product_image(
    tmp_path, has_exact_match, batched_preferences
):
    agent = build_agent(tmp_path)
    agent.cache.items = [
        stock_item("14-pro-512", "iPhone 14 Pro", "512GB", 95, 3320),
        stock_item("16-pro-max-1tb", "iPhone 16 Pro Max", "1TB", 92, 6160),
        stock_item("17-256", "iPhone 17", "256GB", 100, 5650),
        stock_item("14-pro-max-1tb", "iPhone 14 Pro Max", "1TB", 100, 4400),
    ]
    if has_exact_match:
        agent.cache.items.append(stock_item("13-pro-max-1tb", "iPhone 13 Pro Max", "1TB", 100, 3550))
    caption_history = (
        "Legenda da imagem: Boa noite, tudo bem? Gostaria de mais informações sobre "
        "o financiamento. Teria juros?\n"
        "Descricao visual da imagem recebida: iPhone 14 Pro 1 TB preto espacial, "
        "bateria 100%, R$ 3.400,00 ou 18x de R$ 233,77."
    )
    history = [
        {"role": "user", "content": caption_history},
        {"role": "assistant", "content": "A taxa do cartão depende do parcelamento."},
    ]
    availability_question = "E gostaria de saber se esse está disponível"
    unavailable = await agent.respond(availability_question, history=history)
    assert unavailable.product_references == []
    assert "iPhone 14 Pro de 1TB" in unavailable.reply
    assert "512" not in unavailable.reply
    assert "outro modelo ou capacidade?" in unavailable.reply

    history.extend(
        [
            {"role": "user", "content": availability_question},
            {"role": "assistant", "content": unavailable.reply},
        ]
    )
    preference = "Poxa ... a questão seria a memória e a bateria"
    battery_question = "Caso algum desses estivesse 100%"
    if batched_preferences:
        battery_question = f"{preference}\n{battery_question}"
    else:
        history.append({"role": "user", "content": preference})
    battery = await agent.respond(battery_question, history=history)
    assert battery.product_references == []
    assert "Nenhuma unidade disponível do iPhone 14 Pro está com bateria em 100%" in battery.reply
    assert "95%" not in battery.reply
    history.extend(
        [
            {"role": "user", "content": battery_question},
            {"role": "assistant", "content": battery.reply},
            {"role": "user", "content": "Entendi"},
        ]
    )
    broadened = await agent.respond("Podem ser outros modelos, além do 14", history=history)
    if has_exact_match:
        assert broadened.product_references == ["13-pro-max-1tb"]
        assert "iphone 13 pro max" in broadened.reply.lower()
        assert "3.550,00" in broadened.reply
        history.extend(
            [
                {"role": "user", "content": "Podem ser outros modelos, além do 14"},
                {"role": "assistant", "content": broadened.reply},
            ]
        )
        installment = await agent.respond(
            "Se eu pegar o 13 pro max, em 18x, você já conseguiria simular os juros?",
            history=history,
        )
        assert "18x de R$ 244,09 (total R$ 4.393,56)" in installment.reply
        assert "R$ 843,56" in installment.reply
        assert "\n1x de" not in installment.reply
    else:
        assert broadened.product_references == []
        assert "Você prefere manter a capacidade ou a saúde da bateria?" in broadened.reply
    assert "6.160,00" not in broadened.reply
    assert "5.650,00" not in broadened.reply
    assert "4.400,00" not in broadened.reply

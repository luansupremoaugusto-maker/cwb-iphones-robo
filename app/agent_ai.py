"""Build customer agents and record model calls."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from agents import Agent, ModelSettings, Runner, function_tool

from app.adapters.mercado_phone import InventoryCache
from app.adapters.mercado_phone_files import MAX_PRODUCT_PHOTOS
from app.config import Settings
from app.faq import FAQStore
from app.installments import format_installment_table
from app.llm_usage import economy_mode, agent_run_usage, record_llm_usage_safely
from app.safety import protect_customer_decision
from app.schemas import AgentDecision, TurnInterpretation
from app.trade_in import TRADE_IN_FORM

AGENT_INSTRUCTIONS = (
    Path(__file__).with_name("agent_instructions.md").read_text(encoding="utf-8").strip()
)


def build_customer_agent(cache: InventoryCache, faq: FAQStore, settings: Settings) -> Agent:
    import app.agent as rules

    @function_tool
    async def search_catalog(query: str) -> str:
        """Busca produtos, preços, cor, bateria e disponibilidade no catálogo da loja."""
        items = await cache.search(query, limit=5)
        return json.dumps([rules._public_item(item) for item in items], ensure_ascii=False)

    @function_tool
    async def get_product_availability(product_id: str) -> str:
        """Consulta um produto pelo identificador retornado pela busca."""
        item = await cache.get(product_id)
        return json.dumps(
            rules._public_item(item) if item else {"encontrado": False}, ensure_ascii=False
        )

    @function_tool
    async def list_available_products() -> str:
        """Lista seminovos, lacrados a pronta entrega e lacrados por encomenda."""
        method = getattr(cache, "list_available_products", None)
        if not callable(method):
            return json.dumps({"encontrado": False, "motivo": "Lista de disponibilidade indisponível"})
        result = await method()
        if result.get("encontrado"):
            result["mensagem_pronta"] = rules._format_available_products(result)
        return json.dumps(result, ensure_ascii=False)

    @function_tool
    async def get_product_photos(product_query: str) -> str:
        """Retorna somente fotos aprovadas cadastradas para o produto solicitado."""
        finder = getattr(cache, "find_product_photos", None)
        if callable(finder):
            try:
                selected = await finder(product_query)
            except Exception:
                selected = None
            if selected is None:
                return json.dumps({"encontrado": False, "produtos": []}, ensure_ascii=False)
            urls = list(getattr(selected, "photo_urls", []) or [])[:MAX_PRODUCT_PHOTOS]
            products = (
                [
                    {
                        "nome": selected.name,
                        "capacidade": selected.capacity,
                        "fotos": urls,
                    }
                ]
                if urls
                else []
            )
            return json.dumps({"encontrado": bool(products), "produtos": products}, ensure_ascii=False)

        items = await cache.search(product_query, limit=5)
        products = [
            {
                "nome": item.name,
                "capacidade": item.capacity,
                "fotos": list(getattr(item, "photo_urls", []) or [])[:MAX_PRODUCT_PHOTOS],
            }
            for item in items
            if getattr(item, "photo_urls", [])
        ]
        return json.dumps({"encontrado": bool(products), "produtos": products}, ensure_ascii=False)

    @function_tool
    async def simulate_all_installments(product_query: str) -> str:
        """Calcula e devolve todas as parcelas de 1x a 18x para um produto."""
        method = getattr(cache, "simulate_all_installments", None)
        if not callable(method):
            return json.dumps({"encontrado": False, "motivo": "Tabela de parcelamento indisponível"})
        result = await method(product_query)
        if result.get("encontrado"):
            result["mensagem_pronta"] = format_installment_table(result)
        return json.dumps(result, ensure_ascii=False)

    @function_tool
    async def simulate_all_installments_with_entry(product_query: str, entry_amount_brl: float) -> str:
        """Calcula 1x a 18x sobre o saldo que sobra depois de uma entrada à vista."""
        method = getattr(cache, "simulate_all_installments_with_entry", None)
        if not callable(method):
            return json.dumps({"encontrado": False, "motivo": "Cálculo com entrada indisponível"})
        result = await method(product_query, entry_amount_brl)
        if result.get("encontrado"):
            result["mensagem_pronta"] = format_installment_table(result)
        return json.dumps(result, ensure_ascii=False)

    @function_tool
    def get_store_information(topic: str) -> str:
        """Retorna uma informação aprovada no FAQ da loja."""
        return faq.get(topic)

    store_name = faq.get("store_name") or "cwb.iphones"
    assistant_name = faq.get("assistant_name") or "Steve"
    instructions = AGENT_INSTRUCTIONS.format(store_name=store_name, assistant_name=assistant_name)
    instructions += (
        "\n\nUse o formulário abaixo no próprio WhatsApp quando iniciar uma avaliação. "
        "Se o cliente enviar uma foto do aparelho, considere os dados legíveis como "
        "informações da avaliação e use o histórico para identificar se é uma troca. "
        "O formulário está disponível aqui. Envie-o diretamente quando for necessário.\n\n"
        + TRADE_IN_FORM
    )
    model_settings = ModelSettings(
        reasoning={"effort": settings.openai_reasoning_effort},
        verbosity="low",
    )
    return Agent(
        name=f"Atendimento {store_name}",
        instructions=instructions,
        model=settings.openai_model,
        model_settings=model_settings,
        tools=[
            search_catalog,
            get_product_availability,
            list_available_products,
            get_product_photos,
            simulate_all_installments,
            simulate_all_installments_with_entry,
            get_store_information,
        ],
        output_type=AgentDecision,
    )


class CustomerAI:
    def _record_model_run(
        self,
        stage: str,
        started_at: float,
        *,
        result: Any = None,
        error: Exception | None = None,
    ) -> None:
        record_llm_usage_safely(
            self.usage_recorder,
            stage=stage,
            model=self.settings.openai_model,
            status="error" if error is not None else "success",
            duration_ms=round((time.perf_counter() - started_at) * 1000),
            usage=agent_run_usage(result) if result is not None else None,
            error=error,
        )

    async def _run_customer_agent(
        self,
        text: str,
        history: list[dict[str, str]] | None,
        image_description: str | None = None,
        interpretation: TurnInterpretation | None = None,
    ) -> AgentDecision | None:
        import app.agent as rules

        if not self.settings.openai_api_key or self.agent is None:
            return None

        context_lines = []
        for item in (history or [])[-12:]:
            role = "Cliente" if item.get("role") == "user" else "Atendente virtual"
            context_lines.append(f"{role}: {item.get('content', '')}")
        if interpretation is not None:
            context_lines.append(
                "Interpretação contextual do turno (não contém fatos comerciais): "
                + json.dumps(
                    interpretation.model_dump(mode="json", exclude_none=True),
                    ensure_ascii=False,
                )
            )
        current = text.strip() or "O cliente enviou uma mensagem sem texto."
        if image_description:
            current += f"\nDescrição cautelosa da imagem: {image_description}"
        prompt = "\n".join([*context_lines, f"Cliente: {current}"])
        started_at = time.perf_counter()
        try:
            if rules._office_recess():
                prompt = (
                    "Regra vigente: escritório fechado até 04/01/2027 às 9h. "
                    "Só atendimento online e entregas por Pix antecipado. "
                    "Não ofereça retirada antes do retorno nem confirme reservas.\n" + prompt
                )
            agent = self.agent
            if economy_mode() and self.settings.openai_reasoning_effort not in {"none", "low"}:
                agent = agent.clone(model_settings=ModelSettings(reasoning={"effort": "low"}, verbosity="low"))
            result = await Runner.run(agent, prompt, max_turns=6)
        except Exception as exc:
            self._record_model_run("customer_agent", started_at, error=exc)
            return None
        self._record_model_run("customer_agent", started_at, result=result)
        try:
            output = result.final_output
            decision = (
                output if isinstance(output, AgentDecision) else AgentDecision.model_validate(output)
            )
            decision = rules._ensure_trade_in_form_before_handoff(
                decision,
                text,
                history,
                image_description=image_description,
            )
            return protect_customer_decision(
                self._sanitize_image_urls(
                    decision,
                    approved_urls=self._approved_catalog_photo_urls(),
                )
            )
        except Exception:
            return None

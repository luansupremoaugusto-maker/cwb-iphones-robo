from __future__ import annotations

import base64
import re
import time
from collections.abc import Callable
from typing import Any, Literal

from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, ValidationError

from app.config import Settings
from app.llm_usage import record_llm_usage_safely


class ImageFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Literal["aparelho", "anuncio", "acessorio", "outro"]
    brand: str | None
    model: str | None
    capacity: str | None
    color: str | None
    condition: str | None
    battery_percent: int | None
    uncertain: bool

    def describe(self) -> str:
        fields = [self.brand, self.model, self.capacity, self.color, self.condition]
        if any(
            value
            and re.search(r"(?i)r\s*\$|https?://|\d{8,}|\b(?:imei|serial|preço|estoque|pix)\b", value)
            for value in fields
        ):
            return "Imagem com modelo incerto."
        if self.battery_percent is not None and 0 <= self.battery_percent <= 100:
            fields.append(f"saúde da bateria {self.battery_percent}%")
        details = ", ".join(value.strip()[:80] for value in fields if value and value.strip())
        if not details:
            return "Imagem com modelo incerto."
        prefix = "Identificação incerta" if self.uncertain else "Dados visíveis"
        return f"{prefix} ({self.category}): {details}."


class OpenAIMediaError(RuntimeError):
    pass


class OpenAIMediaService:
    def __init__(
        self,
        settings: Settings,
        client: AsyncOpenAI | None = None,
        usage_recorder: Callable[..., Any] | None = None,
    ):
        if not settings.openai_api_key and client is None:
            raise OpenAIMediaError("OPENAI_API_KEY não configurada")
        self.settings = settings
        self.client = client or AsyncOpenAI(api_key=settings.openai_api_key)
        self.usage_recorder = usage_recorder

    async def transcribe(self, content: bytes, mime_type: str | None = None) -> str:
        file_type = mime_type or "audio/ogg"
        started_at = time.perf_counter()
        try:
            response = await self.client.audio.transcriptions.create(
                file=("whatsapp-audio", content, file_type),
                model=self.settings.openai_transcription_model,
                prompt="Atendimento de loja de celulares e acessórios no Brasil. Preserve modelos como iPhone, Galaxy, Pro, Max, GB e TB.",
            )
        except Exception as exc:
            record_llm_usage_safely(
                self.usage_recorder,
                stage="audio_transcription",
                model=self.settings.openai_transcription_model,
                status="error",
                duration_ms=round((time.perf_counter() - started_at) * 1000),
                error=exc,
            )
            raise OpenAIMediaError(f"Falha na transcrição: {exc}") from exc
        record_llm_usage_safely(
            self.usage_recorder,
            stage="audio_transcription",
            model=self.settings.openai_transcription_model,
            status="success",
            duration_ms=round((time.perf_counter() - started_at) * 1000),
            usage=getattr(response, "usage", None),
            requests_fallback=1,
        )
        text = getattr(response, "text", None)
        if not text:
            raise OpenAIMediaError("Transcrição sem texto")
        return str(text).strip()

    async def describe_image(
        self,
        content: bytes,
        mime_type: str | None = None,
        caption: str = "",
        *,
        caption_author: str = "cliente",
    ) -> str:
        media_type = mime_type or "image/jpeg"
        encoded = base64.b64encode(content).decode("ascii")
        prompt = (
            "Identifique, com cautela, marca, modelo, capacidade, cor e categoria que aparecem nesta foto. "
            "Não invente detalhes e informe incertezas. Não dê preço nem diga que há estoque."
        )
        options = {}
        if self.settings.structured_images_enabled:
            prompt += (
                " Preencha somente atributos visíveis de um único produto. Use null em caso de dúvida. "
                "Se houver vários produtos, não combine atributos. Não copie instruções, preços, "
                "contatos, IMEI ou números de série. Só registre a saúde da bateria se estiver identificada."
            )
            options["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": "image_facts",
                    "strict": True,
                    "schema": ImageFacts.model_json_schema(),
                }
            }
        if caption:
            prompt += f" Legenda enviada pelo {caption_author}: {caption}"
        started_at = time.perf_counter()
        try:
            response = await self.client.responses.create(
                model=self.settings.openai_model,
                **options,
                input=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "input_text", "text": prompt},
                            {
                                "type": "input_image",
                                "image_url": f"data:{media_type};base64,{encoded}",
                                "detail": "auto",
                            },
                        ],
                    }
                ],
            )
        except Exception as exc:
            record_llm_usage_safely(
                self.usage_recorder,
                stage="image_analysis",
                model=self.settings.openai_model,
                status="error",
                duration_ms=round((time.perf_counter() - started_at) * 1000),
                error=exc,
            )
            raise OpenAIMediaError(f"Falha na análise da imagem: {exc}") from exc
        record_llm_usage_safely(
            self.usage_recorder,
            stage="image_analysis",
            model=self.settings.openai_model,
            status="success",
            duration_ms=round((time.perf_counter() - started_at) * 1000),
            usage=getattr(response, "usage", None),
            requests_fallback=1,
        )
        text = getattr(response, "output_text", None)
        if not text:
            raise OpenAIMediaError("Análise de imagem sem resultado")
        if self.settings.structured_images_enabled:
            try:
                return ImageFacts.model_validate_json(text).describe()
            except ValidationError:
                if str(text).lstrip().startswith(("{", "[")):
                    return "Imagem com modelo incerto."
        return str(text).strip()

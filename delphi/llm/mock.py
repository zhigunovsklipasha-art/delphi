"""Детерминированный заглушечный LLM — для юнит-тестов и оффлайн-прогона."""

from __future__ import annotations

import json
from typing import Any, Sequence

from .base import LLMClient, LLMResponse, Usage


class MockClient(LLMClient):
    """Отвечает эхом входного промпта, сохраняя JSON-структуру.

    Если в промпте есть маркер ``MOCK::<json>``, вернёт этот JSON как ответ.
    """

    name = "mock"

    def __init__(self, model: str = "mock", **_: Any) -> None:
        super().__init__(model=model)

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        if "MOCK::" in prompt:
            payload = prompt.split("MOCK::", 1)[1].strip()
            text = payload
        else:
            text = json.dumps({"echo": prompt[:400]}, ensure_ascii=False)
        resp = LLMResponse(text=text, usage=Usage(1, 1), model=self.model)
        self.total_usage.add(resp.usage)
        return resp

    def complete_many(
        self,
        items: Sequence[dict[str, Any]],
        **kwargs: Any,
    ) -> list[LLMResponse]:
        return [self.complete(item["prompt"]) for item in items]

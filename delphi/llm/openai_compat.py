"""OpenAI-совместимый LLM-бэкенд на чистой стандартной библиотеке.

Никаких зависимостей: HTTP через ``urllib``. Так движок тянется в любой
контейнер без pip-install.

Для MiniMax: ``base_url=https://api.minimax.io/v1``,
``model=MiniMax-M3.1-Flash``, ключ — M Plan API key.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Sequence

from .base import LLMClient, LLMError, LLMResponse, LLMTimeout, Usage


class OpenAICompatClient(LLMClient):
    """Клиент к /chat/completions с OpenAI-совместимым телом запроса."""

    name = "openai"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = 180.0,
        max_retries: int = 3,
        temperature: float = 0.7,
        json_temperature: float = 0.2,
        max_tokens: int = 4096,
        reasoning_effort: str = "",
        extra_body: dict[str, Any] | None = None,
        **_: Any,
    ) -> None:
        super().__init__(model=model)
        if not api_key:
            raise LLMError(
                "Не задан API-ключ. Задайте DELPHI_API_KEY или используйте бэкенд bridge."
            )
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.temperature = temperature
        self.json_temperature = json_temperature
        self.max_tokens = max_tokens
        self.reasoning_effort = reasoning_effort
        self.extra_body = extra_body or {}

    # ── низкий уровень ───────────────────────────────────────────────────
    def _payload(
        self,
        prompt: str,
        system: str | None,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        body.update(self.extra_body)
        return body

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            body = resp.read().decode("utf-8")
        return json.loads(body)

    def _one(
        self,
        prompt: str,
        system: str | None,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> LLMResponse:
        payload = self._payload(prompt, system, temperature, max_tokens, json_mode)
        last_error: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                raw = self._post(payload)
                return self._parse(raw)
            except urllib.error.HTTPError as exc:  # pragma: no cover - сетевой путь
                detail = exc.read().decode("utf-8", "replace")[:600]
                last_error = LLMError(f"HTTP {exc.code} от {self.base_url}: {detail}")
                if exc.code in (400, 401, 403, 404):
                    break
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = LLMError(f"Сетевая ошибка при обращении к {self.base_url}: {exc}")
            time.sleep(min(2 ** attempt, 8))
        raise last_error or LLMError("Неизвестная ошибка LLM")

    @staticmethod
    def _parse(raw: dict[str, Any]) -> LLMResponse:
        choices = raw.get("choices") or []
        text = ""
        if choices:
            message = choices[0].get("message") or {}
            content = message.get("content")
            if isinstance(content, list):  # некоторые провайдеры дают массив частей
                text = "".join(
                    part.get("text", "") for part in content if isinstance(part, dict)
                )
            elif isinstance(content, str):
                text = content
            if not text:
                text = choices[0].get("text", "") or ""
        usage_raw = raw.get("usage") or {}
        usage = Usage(
            prompt_tokens=int(usage_raw.get("prompt_tokens", 0) or 0),
            completion_tokens=int(usage_raw.get("completion_tokens", 0) or 0),
        )
        return LLMResponse(text=text, usage=usage, model=raw.get("model", ""), raw=raw)

    # ── публичный контракт ───────────────────────────────────────────────
    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        temp = self.json_temperature if json_mode else self.temperature
        if temperature is not None:
            temp = temperature
        resp = self._one(
            prompt,
            system,
            temp,
            max_tokens or self.max_tokens,
            json_mode,
        )
        self.total_usage.add(resp.usage)
        return resp

    def complete_many(
        self,
        items: Sequence[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> list[LLMResponse]:
        """Один HTTP-запрос на несколько промптов (некоторые endpoint'ы
        поддерживают список сообщений только по одному, поэтому здесь —
        последовательные вызовы, но с общим счётчиком токенов)."""
        return [
            self.complete(
                item["prompt"],
                system=item.get("system"),
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=json_mode,
            )
            for item in items
        ]

"""Сборка LLM-клиента по конфигурации."""

from __future__ import annotations

from pathlib import Path

from ..config import Config, LLMConfig
from .agent_bridge import AgentBridgeClient
from .base import LLMClient
from .mock import MockClient
from .openai_compat import OpenAICompatClient


def build_llm(cfg: Config, *, workspace: Path | None = None) -> LLMClient:
    """Создаёт LLM-клиент.

    ``bridge``  — файловая очередь, которую обслуживает оператор;
    ``openai``  — любой OpenAI-совместимый endpoint (в т.ч. MiniMax);
    ``mock``    — детерминированная заглушка.
    """
    llm: LLMConfig = cfg.llm
    backend = (llm.backend or "bridge").lower()

    if backend == "mock":
        return MockClient(model=llm.model)

    if backend in {"bridge", "agent", "operator"}:
        bridge_dir = llm.bridge_dir
        if workspace is not None and not Path(bridge_dir).is_absolute():
            bridge_dir = str(workspace / bridge_dir)
        # оператор отвечает вручную или другой моделью — ждём дольше
        return AgentBridgeClient(
            bridge_dir, timeout=llm.bridge_timeout, model="operator"
        )

    if backend in {"openai", "minimax", "api"}:
        return OpenAICompatClient(
            base_url=llm.base_url,
            api_key=llm.api_key,
            model=llm.model,
            timeout=llm.timeout,
            max_retries=llm.max_retries,
            temperature=llm.temperature,
            json_temperature=llm.json_temperature,
            max_tokens=llm.max_tokens,
            reasoning_effort=llm.reasoning_effort,
            extra_body=llm.extra_body,
        )

    raise ValueError(f"Неизвестный LLM-бэкенд: {llm.backend}")

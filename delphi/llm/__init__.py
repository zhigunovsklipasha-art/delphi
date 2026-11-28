"""LLM-бэкенды.

* :class:`OpenAICompatClient` — любой OpenAI-совместимый endpoint
  (MiniMax: ``https://api.minimax.io/v1`` + ``MiniMax-M3.1-Flash``).
* :class:`AgentBridgeClient` — файловый мост к живому агенту: движок пишет
  запрос в очередь, оператор (например, Mavis) отвечает файлом. Позволяет
  запускать движок вообще без API-ключей.
* :class:`MockClient` — детерминированный заглушечный бэкенд для тестов.
"""

from .base import LLMClient, LLMResponse, Usage, LLMError, LLMTimeout
from .openai_compat import OpenAICompatClient
from .agent_bridge import AgentBridgeClient, BridgeRequest, BridgeResponse
from .mock import MockClient

__all__ = [
    "LLMClient",
    "LLMResponse",
    "Usage",
    "LLMError",
    "LLMTimeout",
    "OpenAICompatClient",
    "AgentBridgeClient",
    "BridgeRequest",
    "BridgeResponse",
    "MockClient",
]

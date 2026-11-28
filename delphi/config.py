"""Конфигурация движка.

Всё задаётся через переменные окружения или файл ``.env`` в рабочей
директории. Значения по умолчанию подобраны так, чтобы движок запускался
«из коробки» без единой настройки (в режиме ``bridge`` LLM обслуживает
оператор — например, Mavis — через файловую очередь).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass
class LLMConfig:
    """Параметры LLM-бэкенда."""

    backend: str = "bridge"          # bridge | openai | mock
    base_url: str = "https://api.minimax.io/v1"
    api_key: str = ""
    model: str = "MiniMax-M3.1-Flash"
    temperature: float = 0.7
    json_temperature: float = 0.2
    max_tokens: int = 4096
    timeout: float = 180.0
    # Мостом обслуживает живой оператор (человек или LLM-агент) — ждать
    # ответа нужно дольше, чем ответ API.
    bridge_timeout: float = 1800.0
    max_retries: int = 3
    bridge_dir: str = "./llm-bridge"
    reasoning_effort: str = ""       # например "low"/"max" для MiniMax
    extra_body: dict[str, Any] = field(default_factory=dict)


@dataclass
class Config:
    """Корневая конфигурация."""

    workspace: str = "./delphi-workspace"
    llm: LLMConfig = field(default_factory=LLMConfig)

    # ── Пайплайн симуляции ───────────────────────────────────────────────
    default_agents: int = 12
    default_rounds: int = 4
    default_minutes_per_round: int = 60
    default_max_concurrency: int = 6

    # ── Граф знаний ──────────────────────────────────────────────────────
    chunk_chars: int = 4000
    chunk_overlap: int = 300
    entity_resolve_threshold: float = 0.86

    # ── Слой респондентов ───────────────────────────────────────────────
    survey_sampling: bool = True     # вычитать ожидаемую ошибку выборки

    def ensure_workspace(self) -> Path:
        ws = Path(self.workspace).expanduser().resolve()
        (ws / "bridge").mkdir(parents=True, exist_ok=True)
        (ws / "graph").mkdir(parents=True, exist_ok=True)
        (ws / "personas").mkdir(parents=True, exist_ok=True)
        (ws / "runs").mkdir(parents=True, exist_ok=True)
        return ws

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def load_config(workspace: str | None = None) -> Config:
    """Собирает конфигурацию из окружения (``.env`` + переменные)."""

    _load_dotenv(Path.cwd() / ".env")

    llm = LLMConfig(
        backend=os.environ.get("DELPHI_LLM_BACKEND", "bridge").strip().lower(),
        base_url=os.environ.get("DELPHI_BASE_URL", "https://api.minimax.io/v1").rstrip("/"),
        api_key=os.environ.get("DELPHI_API_KEY") or os.environ.get("MINIMAX_API_KEY", ""),
        model=os.environ.get("DELPHI_MODEL", "MiniMax-M3.1-Flash"),
        temperature=float(os.environ.get("DELPHI_TEMPERATURE", "0.7")),
        json_temperature=float(os.environ.get("DELPHI_JSON_TEMPERATURE", "0.2")),
        max_tokens=int(os.environ.get("DELPHI_MAX_TOKENS", "4096")),
        timeout=float(os.environ.get("DELPHI_TIMEOUT", "180")),
        bridge_timeout=float(os.environ.get("DELPHI_BRIDGE_TIMEOUT", "1800")),
        max_retries=int(os.environ.get("DELPHI_MAX_RETRIES", "3")),
        bridge_dir=os.environ.get("DELPHI_BRIDGE_DIR", "./llm-bridge"),
        reasoning_effort=os.environ.get("DELPHI_REASONING_EFFORT", ""),
    )

    cfg = Config(
        workspace=workspace or os.environ.get("DELPHI_WORKSPACE", "./delphi-workspace"),
        llm=llm,
        default_agents=int(os.environ.get("DELPHI_AGENTS", "12")),
        default_rounds=int(os.environ.get("DELPHI_ROUNDS", "4")),
        default_minutes_per_round=int(os.environ.get("DELPHI_MINUTES_PER_ROUND", "60")),
        default_max_concurrency=int(os.environ.get("DELPHI_CONCURRENCY", "6")),
        entity_resolve_threshold=float(os.environ.get("DELPHI_RESOLVE_THRESHOLD", "0.86")),
        survey_sampling=_env_bool("DELPHI_SURVEY_SAMPLING", True),
    )
    return cfg


def dump_config(cfg: Config, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return p

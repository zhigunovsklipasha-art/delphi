"""Базовые контракты LLM-слоя + утилиты работы со структурированным выводом.

Модели в этом движке почти всегда возвращают JSON, поэтому большая часть
кода — это надёжный парсинг: вырезание ```json блоков, починка обрезанного
вывода, извлечение первого валидного объекта/массива.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence


class LLMError(RuntimeError):
    """Ошибка обращения к LLM."""


class LLMTimeout(LLMError):
    """Таймаут ожидания ответа."""


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, other: "Usage") -> None:
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens

    def to_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


@dataclass
class LLMResponse:
    text: str
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    def json(self, default: Any = None) -> Any:
        """Разбирает ответ как JSON, чиня типовые поломки."""
        return extract_json(self.text, default=default)


class LLMClient:
    """Интерфейс LLM-бэкенда.

    Наследники обязаны реализовать ``complete`` и ``complete_many``.
    """

    name = "base"

    def __init__(self, model: str = "", **_: Any) -> None:
        self.model = model
        self.total_usage = Usage()

    # ── основной контракт ────────────────────────────────────────────────
    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        raise NotImplementedError

    def complete_many(
        self,
        items: Sequence[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> list[LLMResponse]:
        """Батчевый вызов.

        ``items`` — список словарей с ключами ``prompt`` и опционально
        ``system``. Реализация по умолчанию — последовательные вызовы;
        батчевые бэкенды переопределяют метод.
        """
        out: list[LLMResponse] = []
        for item in items:
            out.append(
                self.complete(
                    item["prompt"],
                    system=item.get("system"),
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_mode=json_mode,
                )
            )
        return out


# ── Утилиты разбора JSON ────────────────────────────────────────────────

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)


def strip_code_fences(text: str) -> str:
    """Убирает markdown-обёртку ```json ... ```."""
    if not text:
        return ""
    m = _FENCE_RE.search(text)
    if m:
        return m.group(1).strip()
    return text.strip()


def extract_json(text: str, default: Any = None) -> Any:
    """Достаёт JSON из ответа модели.

    Порядок попыток: весь текст → блок ```json → первый объект/массив
    сбалансированными скобками → починка обрезанного хвоста.
    """
    if text is None:
        return default
    raw = text.strip()
    if not raw:
        return default

    for candidate in (raw, strip_code_fences(raw)):
        candidate = candidate.strip()
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass

    balanced = _first_balanced(candidate)
    if balanced is not None:
        try:
            return json.loads(balanced)
        except json.JSONDecodeError:
            pass

    repaired = repair_truncated_json(candidate)
    if repaired:
        try:
            return json.loads(repaired)
        except json.JSONDecodeError:
            pass

    return default


def _first_balanced(text: str) -> str | None:
    """Ищет первый сбалансированный {..} или [..] блок (с учётом строк)."""
    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    if not starts:
        return None
    start = min(starts)
    opener = text[start]
    closer = "}" if opener == "{" else "]"
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def repair_truncated_json(text: str) -> str | None:
    """Чинит обрезанный JSON: закрывает строки, скобки и массивы."""
    if not text:
        return None
    text = strip_code_fences(text).strip()
    if not text:
        return None

    in_str = False
    esc = False
    stack: list[str] = []
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]" and stack:
            stack.pop()

    out = text
    if in_str:
        out += '"'
    out = re.sub(r",\s*$", "", out)
    out = re.sub(r":\s*$", "", out)
    for opener in reversed(stack):
        out += "}" if opener == "{" else "]"
    return out or None


def coerce_to_str_list(value: Any) -> list[str]:
    """Приводит произвольное значение к списку строк."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            out.extend(coerce_to_str_list(item))
        return out
    if isinstance(value, dict):
        for key in ("text", "value", "name", "description", "summary"):
            if key in value:
                return coerce_to_str_list(value[key])
        return [json.dumps(value, ensure_ascii=False)]
    return [str(value)]


def truncate(text: str, limit: int = 6000) -> str:
    """Обрезает текст по границе предложения/слова."""
    if text is None:
        return ""
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in ("\n\n", "\n", ". ", " "):
        idx = cut.rfind(sep)
        if idx > limit * 0.6:
            return cut[: idx + len(sep)].rstrip()
    return cut.rstrip()


def batched(items: Iterable[Any], size: int) -> Iterable[list[Any]]:
    """Режет последовательность на чанки заданного размера."""
    buf: list[Any] = []
    for item in items:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf

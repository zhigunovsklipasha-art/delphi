"""Подстановка значений в шаблоны промптов.

Почему не ``str.format()``: в шаблонах промптов много фигурных скобок —
это примеры JSON, которые LLM должен увидеть в исходном виде. ``format()``
считает их placeholders: либо падает с ``KeyError``, либо молча вырезает
куски текста. Поэтому подстановка идёт простой заменой ``{ключ}`` на значение.

Пример::

    fill(SIM_PROMPT, topic="тариф", round_no=1)
"""
from __future__ import annotations

from typing import Any


def fill(template: str, **values: Any) -> str:
    """Подставляет значения в шаблон: ``{ключ}`` → значение."""
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out

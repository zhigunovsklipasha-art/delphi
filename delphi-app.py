"""Запуск панели Delphi двойным кликом.

Ярлык на рабочем столе запускает этот файл через pythonw.exe:
сервер поднимается, браузер открывается сам, консольного окна нет.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from delphi.app import serve  # noqa: E402


def main() -> int:
    serve(ROOT / "ws", host="127.0.0.1", port=8765, open_browser=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

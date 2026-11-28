"""Запуск панели Delphi двойным кликом.

Ярлык на рабочем столе запускает этот файл через pythonw.exe:
сервер поднимается, браузер открывается сам, консольного окна нет.
Если панель уже запущена — просто открывается в браузере, второй
экземпляр сервера не поднимается.
"""

from __future__ import annotations

import sys
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = 8765
URL = "http://%s:%d/" % (HOST, PORT)


def already_running() -> bool:
    """Проверяет, отвечает ли уже поднятая панель."""
    try:
        with urllib.request.urlopen(URL + "api/state", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


def main() -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    if already_running():
        webbrowser.open(URL)
        return 0

    from delphi.app import serve  # noqa: E402

    serve(ROOT / "ws", host=HOST, port=PORT, open_browser=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

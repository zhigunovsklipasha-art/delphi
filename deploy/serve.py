"""Серверная обёртка панели Delphi — для контейнерного развёртывания.

Запуск в контейнере::

    PORT=8080 DELPHI_WORKSPACE=/workspace python deploy/serve.py

Чем отличается от `python -m delphi app`:

* слушает порт из переменной окружения ``PORT`` — её задаёт платформа
  (Serverless Containers, Cloud Run и т. п.);
* отдаёт ``/healthz`` без авторизации — это health-check платформы;
* прячет панель за токеном ``DELPHI_TOKEN`` (в ссылке, заголовке или куке);
* блокирует кнопку «Остановить» — в контейнере сервер гасить нельзя.

Только стандартная библиотека — как и весь остальной проект.
"""

from __future__ import annotations

import os
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from delphi.app import App, Handler  # noqa: E402


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class ServerHandler(Handler):
    """HTTP-обработчик панели с health-check и токеном."""

    protocol_version = "HTTP/1.1"

    app: App
    token: str = ""
    allow_shutdown: bool = False

    # ── вспомогательное ────────────────────────────────────────────────

    def _query_token(self) -> str:
        query = parse_qs(urlparse(self.path).query)
        return (query.get("token") or [""])[0]

    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == "delphi_token":
                return value
        return ""

    def _authorized(self) -> bool:
        if not self.token:
            return True
        if self.headers.get("X-Delphi-Token", "").strip() == self.token:
            return True
        if self._query_token() == self.token:
            return True
        return self._cookie_token() == self.token

    def _drain(self) -> None:
        """Читает тело запроса — иначе keep-alive рассинхронизируется."""
        length = int(self.headers.get("Content-Length") or 0)
        if length > 0:
            try:
                self.rfile.read(length)
            except OSError:
                pass

    def _html(self, html: str) -> None:
        """Отдаёт HTML и, если токен пришёл в ссылке, ставит куку."""
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        query_token = self._query_token()
        if self.token and query_token and query_token == self.token:
            self.send_header(
                "Set-Cookie",
                f"delphi_token={self.token}; Path=/; HttpOnly; SameSite=Lax",
            )
        self.end_headers()
        self.wfile.write(body)

    def _deny(self) -> None:
        path = urlparse(self.path).path
        if path.startswith("/api/"):
            self._json({"ok": False, "error": "Нужен токен"}, 401)
            return
        body = (
            "<!doctype html><meta charset=utf-8><title>Delphi — нужен токен</title>"
            "<body style='font:18px/1.6 system-ui;margin:3rem auto;max-width:40rem'>"
            "<h1>Нужен токен</h1>"
            "<p>Добавь к ссылке <code>?token=…</code> — токен выдаёт владелец панели. "
            "После первого запроса он запомнится в браузере.</p>"
        ).encode("utf-8")
        self.send_response(401)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ── маршруты ────────────────────────────────────────────────────────

    def do_GET(self) -> None:  # noqa: N802 — имя задано базовым классом
        if urlparse(self.path).path == "/healthz":
            self._json({"ok": True, "service": "delphi-panel"})
            return
        if not self._authorized():
            self._deny()
            return
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/shutdown" and not self.allow_shutdown:
            self._drain()
            self._json({"ok": False, "error": "В контейнере остановка отключена"}, 403)
            return
        if not self._authorized():
            self._drain()
            self._deny()
            return
        super().do_POST()


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    host = os.environ.get("HOST", "0.0.0.0")
    workspace = os.environ.get("DELPHI_WORKSPACE", "/workspace")
    token = os.environ.get("DELPHI_TOKEN", "").strip()
    allow_shutdown = _flag("DELPHI_ALLOW_SHUTDOWN", False)

    app = App(workspace)
    handler = type(
        "BoundHandler",
        (ServerHandler,),
        {
            "app": app,
            "token": token,
            "allow_shutdown": allow_shutdown,
        },
    )

    httpd = ThreadingHTTPServer((host, port), handler)
    app.server = httpd
    print(f"Панель Delphi: http://{host}:{port}/", flush=True)
    print(f"Рабочая папка:  {app.ws}", flush=True)
    print(f"LLM-бэкенд:    {app.backend()}", flush=True)
    print(
        f"Токен:         {'задан' if token else 'НЕ ЗАДАН — панель открыта всем'}",
        flush=True,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()

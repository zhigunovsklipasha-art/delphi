"""Локальная панель Delphi — приложение для запуска пайплайна.

Запуск::

    python -m delphi --workspace ./ws app --open

Панель умеет:

* запускать шаги пайплайна (граф → персоны → опрос → симуляция → прогноз → отчёт);
* показывать живой лог запуска;
* показывать результаты: граф, персоны, опрос, лента и рынок, отчёт;
* обслуживать мост LLM: очередь запросов к оператору и форма ответа.

Никаких внешних зависимостей — только стандартная библиотека.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .webui import PAGE

PACKAGE_ROOT = Path(__file__).resolve().parent   # .../delphi/delphi
PROJECT_ROOT = PACKAGE_ROOT.parent               # .../delphi
LOG_LIMIT = 5000


@dataclass
class Job:
    """Текущий шаг пайплайна и его лог."""

    name: str = ""
    status: str = "idle"          # idle | running | ok | error
    returncode: int | None = None
    started_at: float = 0.0
    finished_at: float = 0.0
    lines: list[str] = field(default_factory=list)


class App:
    """Состояние панели: рабочая папка, текущий шаг, лог."""

    def __init__(self, workspace: str | Path) -> None:
        self.ws = Path(workspace).expanduser().resolve()
        self.job = Job()
        self.lock = threading.Lock()
        self.server: Any = None
        self.ws.mkdir(parents=True, exist_ok=True)
        # .env рабочей папки влияет на выбор LLM-бэкенда
        from .config import _load_dotenv
        _load_dotenv(self.ws / ".env")

    # ── пути и конфигурация ─────────────────────────────────────────────

    def paths(self) -> dict[str, Path]:
        from .cli import _paths
        from .config import load_config

        return _paths(load_config(str(self.ws)))

    def backend(self) -> str:
        from .config import load_config

        cfg = load_config(str(self.ws))
        if cfg.llm.backend in {"bridge", "agent", "operator"} and not cfg.llm.api_key:
            return "bridge (оператор — LLM-агент)"
        return cfg.llm.backend

    def bridge_dir(self) -> Path:
        from .config import load_config

        cfg = load_config(str(self.ws))
        raw = cfg.llm.bridge_dir
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.ws / path
        return path.resolve()

    # ── состояние для панели ────────────────────────────────────────────

    def state(self) -> dict[str, Any]:
        paths = self.paths()
        ws = paths["workspace"]
        graph_file = ws / "graph" / "graph.json"

        ready = {
            "graph": graph_file.exists(),
            "personas": paths["personas"].exists(),
            "survey": paths["survey"].exists(),
            "sim": paths["sim"].exists(),
            "forecast": paths["forecast"].exists(),
            "report": paths["report"].exists(),
        }
        counts: dict[str, Any] = {}
        if graph_file.exists():
            try:
                stats = json.loads(graph_file.read_text(encoding="utf-8")).get("stats", {})
                counts["entities"] = stats.get("entities")
                counts["edges"] = stats.get("edges")
            except (OSError, json.JSONDecodeError):
                pass
        if ready["personas"]:
            try:
                counts["personas"] = len(json.loads(paths["personas"].read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                pass
        if ready["sim"]:
            try:
                sim = json.loads(paths["sim"].read_text(encoding="utf-8"))
                counts["posts"] = sim.get("items")
                counts["agents"] = sim.get("agents")
            except (OSError, json.JSONDecodeError):
                pass

        with self.lock:
            job = {
                "name": self.job.name,
                "status": self.job.status,
                "returncode": self.job.returncode,
                "elapsed": round((self.job.finished_at or time.time()) - self.job.started_at, 1)
                if self.job.started_at
                else 0.0,
            }
        return {
            "workspace": str(self.ws),
            "backend": self.backend(),
            "ready": ready,
            "counts": counts,
            "job": job,
        }

    def log(self, since: int) -> dict[str, Any]:
        with self.lock:
            lines = self.job.lines[since:]
            total = len(self.job.lines)
            job = {"name": self.job.name, "status": self.job.status}
        return {"lines": lines, "seq": total, "job": job}

    # ── запуск шагов ────────────────────────────────────────────────────

    def build_cmd(self, step: str, p: dict[str, Any]) -> list[str]:
        """Собирает команду CLI для шага."""
        base = [sys.executable, "-m", "delphi", "--workspace", str(self.ws)]

        if step == "init":
            return base + ["init"]

        if step == "build":
            src = str(self.ws / (p.get("file") or "document.txt"))
            cmd = base + ["build", src]
            if p.get("offline"):
                cmd.append("--offline")
            return cmd

        if step == "personas":
            return base + [
                "personas",
                "--audience", str(p.get("audience") or "Взрослое население"),
                "--limit", str(int(p.get("limit") or 12)),
            ]

        if step == "survey":
            cmd = base + ["survey"]
            questions = self.ws / "questions.json"
            if questions.exists():
                cmd += ["--questions", str(questions)]
            if p.get("n"):
                cmd += ["--n", str(int(p["n"]))]
            return cmd

        if step == "simulate":
            cmd = base + [
                "simulate",
                "--topic", str(p.get("topic") or "Обсуждаемый вопрос"),
                "--rounds", str(int(p.get("rounds") or 3)),
            ]
            market = str(p.get("market_question") or "").strip()
            if market:
                cmd += ["--market-question", market]
            return cmd

        if step == "forecast":
            cmd = base + [
                "forecast",
                "--topic", str(p.get("topic") or "Обсуждаемый вопрос"),
                "--question", str(p.get("question") or p.get("topic") or "Сбудется ли обсуждаемое?"),
                "--rounds", str(int(p.get("rounds") or 6)),
            ]
            if p.get("forks"):
                cmd.append("--forks")
            if p.get("ask_model"):
                cmd.append("--ask-model")
            return cmd

        if step == "report":
            return base + [
                "report",
                "--goal", str(p.get("goal") or "Описать, что произошло"),
                "--title", str(p.get("title") or "Отчёт по симуляции"),
            ]

        if step == "interview":
            cmd = base + [
                "interview",
                "--question", str(p.get("question") or "Что ты думаешь по основной теме?"),
                "--topic", str(p.get("topic") or "Обсуждаемый вопрос"),
            ]
            if p.get("agent"):
                cmd += ["--agent", str(p["agent"])]
            return cmd

        raise ValueError(f"Неизвестный шаг: {step}")

    def run(self, step: str, params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            if self.job.status == "running":
                return {"ok": False, "error": "Шаг уже выполняется — дождись его конца"}
            self.job = Job(name=step, status="running", started_at=time.time())

        try:
            cmd = self.build_cmd(step, params)
        except Exception as exc:      # noqa: BLE001 — покажем ошибку в панели
            with self.lock:
                self.job.status = "error"
                self.job.finished_at = time.time()
                self.job.lines.append(f"Ошибка: {exc}")
            return {"ok": False, "error": str(exc)}

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["DELPHI_WORKSPACE"] = str(self.ws)
        root = str(PROJECT_ROOT)
        env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=root,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as exc:
            with self.lock:
                self.job.status = "error"
                self.job.finished_at = time.time()
                self.job.lines.append(f"Не удалось запустить процесс: {exc}")
            return {"ok": False, "error": str(exc)}

        threading.Thread(target=self._pump, args=(proc, step), daemon=True).start()
        return {"ok": True, "step": step, "cmd": cmd}

    def _pump(self, proc: subprocess.Popen, step: str) -> None:
        """Читает вывод процесса в лог и в файл."""
        log_path = self.ws / "runs" / f"{step}.log"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        try:
            with open(log_path, "w", encoding="utf-8") as fh:
                for line in proc.stdout:  # type: ignore[union-attr]
                    line = line.rstrip("\n")
                    with self.lock:
                        self.job.lines.append(line)
                        if len(self.job.lines) > LOG_LIMIT:
                            del self.job.lines[: len(self.job.lines) - LOG_LIMIT // 2]
                    fh.write(line + "\n")
                    fh.flush()
        except OSError:
            pass
        finally:
            code = proc.wait()
            with self.lock:
                self.job.returncode = code
                self.job.status = "ok" if code == 0 else "error"
                self.job.finished_at = time.time()
                self.job.lines.append(f"--- шаг «{step}» завершён, код {code} ---")

    # ── мост LLM ────────────────────────────────────────────────────────

    def bridge_requests(self) -> list[dict[str, Any]]:
        requests_dir = self.bridge_dir() / "requests"
        if not requests_dir.exists():
            return []
        out: list[dict[str, Any]] = []
        for path in sorted(requests_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            out.append(
                {
                    "id": data.get("id", path.stem),
                    "created_at": data.get("created_at"),
                    "items": [
                        {"system": item.get("system"), "prompt": item.get("prompt", "")}
                        for item in data.get("items", [])
                    ],
                }
            )
        return out

    def bridge_answer(self, req_id: str, texts: list[str]) -> dict[str, Any]:
        if not req_id:
            return {"ok": False, "error": "Не указан ID запроса"}
        if not texts:
            return {"ok": False, "error": "Пустой ответ"}
        resp_dir = self.bridge_dir() / "responses"
        resp_dir.mkdir(parents=True, exist_ok=True)
        payload = {"id": req_id, "texts": texts}
        tmp = resp_dir / f"{req_id}.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(resp_dir / f"{req_id}.json")
        return {"ok": True, "id": req_id}

    # ── результаты ──────────────────────────────────────────────────────

    def result(self, kind: str) -> dict[str, Any]:
        paths = self.paths()
        ws = paths["workspace"]

        def read_json(path: Path) -> dict[str, Any] | None:
            if not path.exists():
                return None
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return None

        if kind == "graph":
            data = read_json(ws / "graph" / "graph.json")
            if data is None:
                return {"ok": False, "error": "Граф ещё не построен"}
            return {"ok": True, "data": data}

        if kind == "personas":
            data = read_json(paths["personas"])
            if data is None:
                return {"ok": False, "error": "Персоны ещё не сгенерированы"}
            return {"ok": True, "data": {"personas": data}}

        if kind == "survey":
            data = read_json(paths["survey"])
            if data is None:
                return {"ok": False, "error": "Опрос ещё не проводился"}
            return {"ok": True, "data": data}

        if kind == "sim":
            data = read_json(paths["sim"])
            if data is None:
                return {"ok": False, "error": "Симуляция ещё не прогонялась"}
            return {"ok": True, "data": data}

        if kind == "forecast":
            data = read_json(paths["forecast"])
            if data is None:
                return {"ok": False, "error": "Прогноз ещё не собран"}
            return {"ok": True, "data": data}

        if kind == "report":
            if not paths["report"].exists():
                return {"ok": False, "error": "Отчёт ещё не собран"}
            try:
                text = paths["report"].read_text(encoding="utf-8")
            except OSError as exc:
                return {"ok": False, "error": str(exc)}
            return {"ok": True, "data": {"text": text}}

        return {"ok": False, "error": f"Неизвестный раздел: {kind}"}

    def save_text(self, kind: str, text: str) -> dict[str, Any]:
        """Сохраняет документ или вопросы в рабочую папку."""
        if kind == "document":
            target = self.ws / "document.txt"
        elif kind == "questions":
            target = self.ws / "questions.json"
            try:
                json.loads(text)
            except json.JSONDecodeError as exc:
                return {"ok": False, "error": f"Вопросы — невалидный JSON: {exc}"}
        else:
            return {"ok": False, "error": f"Неизвестный вид текста: {kind}"}
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return {"ok": True, "path": str(target)}

    def shutdown(self) -> dict[str, Any]:
        """Останавливает сервер панели (кнопка «Остановить»)."""
        if self.server is None:
            return {"ok": False, "error": "Сервер не запущен"}
        threading.Thread(target=self.server.shutdown, daemon=True).start()
        return {"ok": True}


class Handler(BaseHTTPRequestHandler):
    """HTTP-обработчик панели."""

    app: App

    server_version = "DelphiPanel/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # тише по умолчанию
        pass

    # ── ответы ──────────────────────────────────────────────────────────

    def _json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    # ── маршруты ────────────────────────────────────────────────────────

    def do_GET(self) -> None:  # noqa: N802 — имя задано базовым классом
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)

        if parsed.path in ("/", "/index.html"):
            return self._html(PAGE)
        if parsed.path == "/api/state":
            return self._json(self.app.state())
        if parsed.path == "/api/log":
            since = int((query.get("since") or ["0"])[0] or 0)
            return self._json(self.app.log(since))
        if parsed.path == "/api/bridge":
            return self._json({"requests": self.app.bridge_requests()})
        if parsed.path == "/api/result":
            kind = (query.get("kind") or [""])[0]
            return self._json(self.app.result(kind))
        return self._json({"error": "Не найдено"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        body = self._body()

        if parsed.path == "/api/step":
            step = str(body.get("step") or "")
            params = body.get("params") or {}
            return self._json(self.app.run(step, params if isinstance(params, dict) else {}))

        if parsed.path == "/api/text":
            return self._json(self.app.save_text(str(body.get("kind") or ""), str(body.get("text") or "")))

        if parsed.path == "/api/bridge/answer":
            texts = body.get("texts")
            if isinstance(texts, str):
                texts = [texts]
            if not isinstance(texts, list):
                texts = [str(body.get("text") or "")]
            return self._json(self.app.bridge_answer(str(body.get("id") or ""), [str(t) for t in texts]))

        if parsed.path == "/api/shutdown":
            return self._json(self.app.shutdown())

        return self._json({"error": "Не найдено"}, 404)


def serve(
    workspace: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
) -> None:
    """Поднимает панель и (по желанию) открывает её в браузере."""
    app = App(workspace)
    handler = type("BoundHandler", (Handler,), {"app": app})

    httpd = None
    for offset in range(10):
        try:
            httpd = ThreadingHTTPServer((host, port + offset), handler)
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit(f"Не удалось занять порт {port} (и следующие 9)")

    actual_port = httpd.server_address[1]
    app.server = httpd
    url = f"http://{host}:{actual_port}/"
    print(f"Панель Delphi: {url}")
    print(f"Рабочая папка:  {app.ws}")
    print(f"LLM-бэкенд:    {app.backend()}")
    print("Закрой окно или нажми Ctrl+C, чтобы остановить.")
    if open_browser:
        threading.Thread(
            target=lambda: (time.sleep(0.8), webbrowser.open(url)), daemon=True
        ).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nПанель остановлена.")
    finally:
        httpd.server_close()


if __name__ == "__main__":  # pragma: no cover
    import argparse

    ap = argparse.ArgumentParser(description="Панель Delphi")
    ap.add_argument("--workspace", default="./delphi-workspace")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true")
    args = ap.parse_args()
    serve(args.workspace, host=args.host, port=args.port, open_browser=args.open)

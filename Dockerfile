# Delphi — панель в контейнере.
# Работает в Yandex Serverless Containers и в любом Docker.
# Внешних зависимостей нет: образ — чистый Python 3.12 + стандартная библиотека.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DELPHI_WORKSPACE=/workspace \
    HOST=0.0.0.0 \
    PORT=8080

WORKDIR /app
COPY . /app

# Рабочая папка движка (в Serverless Containers файловая система в RAM,
# состояние не переживает остановку экземпляра).
RUN mkdir -p /workspace

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/healthz',timeout=4)" || exit 1

CMD ["python", "deploy/serve.py"]

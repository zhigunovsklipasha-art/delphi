# Развёртывание Delphi в Yandex Cloud

Панель Delphi поднимается в **Yandex Serverless Containers**: платформа сама
задаёт порт (`$PORT`), запускает контейнер по запросу и усыпляет его, когда
запросов нет. Домашний сервер не нужен — свет в городе выключают, а облако работает всегда.

Всё, что здесь описано, выполняется один раз; обновление движка — это
`docker build` + `docker push` + новая ревизия (команда в самом конце).

---

## 0. Что понадобится

| Что | Зачем | Статус |
|---|---|---|
| Docker Desktop | собрать и запушить образ | уже стоит (29.10.1) |
| Yandex Cloud CLI (`yc`) | создать реестр, контейнер, ревизию | **не установлен** |
| Платёжный аккаунт Yandex Cloud | биллинг, free tier, стартовый грант | нужно создать в консоли |
| Сервисный аккаунт | тянуть образ из реестра и заливать его | создаётся в консоли |

---

## 1. Установить `yc` (Windows)

Официальный скрипт (спросит, добавлять ли путь в PATH — ответить `Y`):

```powershell
Invoke-Expression (New-Object System.Net.WebClient).DownloadString('https://storage.yandexcloud.net/yandexcloud-yc/install.ps1')
```

Если PowerShell запрещает скрипты — скачай вручную без установщика:

```powershell
curl.exe -O https://storage.yandexcloud.net/yandexcloud-yc/release/yc_windows_amd64.zip
Expand-Archive yc_windows_amd64.zip -DestinationPath .
[System.Environment]::SetEnvironmentVariable("PATH", "$env:PATH;$PWD", "User")
```

Проверка: `yc version`

## 2. Профиль и биллинг

```powershell
yc init                      # вход через браузер, создаёт профиль
yc config set folder-id <ID_каталога>
```

* **Платёжный аккаунт** — консоль → Биллинг. Карта РФ обязательна для активации
  (иностранные карты не принимаются). С картой, привязанной **в момент создания**,
  новый клиент получает стартовый грант **4 000 ₽ на 60 дней** — его хватает,
  чтобы спокойно развернуться и обкатать панель.
* Free tier действует **каждый месяц** и без гранта:
  Serverless Containers — 1 000 000 вызовов, 10 ГБ·час RAM, 5 vCPU·час в месяц.

## 3. Реестр и сервисный аккаунт

```powershell
yc container-registry registry create --name delphi-reg
yc container-registry repository create --name delphi --registry-id <ID_реестра>
```

Сервисный аккаунт (консоль → IAM → сервисные аккаунты) с ролями на каталог:

* `container-registry.images.pusher` — заливать образ,
* `container-registry.images.puller` — тянуть образ при запуске ревизии.

## 4. Задеплоить одной командой

```powershell
$env:DELPHI_TOKEN = "длинный-случайный-токен"
powershell -ExecutionPolicy Bypass -File .\deploy\развернуть-yandex.ps1 `
    -RegistryId <ID_реестра> `
    -ServiceAccountId <ID_сервисного_аккаунта> `
    -ContainerName delphi-panel
```

Скрипт соберёт образ, спросит логин в реестр (`docker login cr.yandex.net` —
логин = ID сервисного аккаунта, пароль = его ключ), зальёт образ, создаст
контейнер и ревизию, включит публичный вызов и напечатает адрес панели.

Токен лучше сгенерировать так:

```powershell
$env:DELPHI_TOKEN = [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")
```

**Токен — единственный замок на публичной панели.** Он передаётся в ссылке
(`?token=…`), после первого запроса сохраняется в куке браузера.
Без токена панель открыта всем, кто знает адрес.

### Если `--env` не поддерживается версией CLI

Тогда `DELPHI_TOKEN` задают в консоли: контейнер → вкладка «Редактор» →
переменные окружения ревизии. Либо пересобрать образ с нужным `ENV`.

---

## 5. Как это устроено (и чего ждать)

* **Порт.** Платформа задаёт `PORT`; контейнер слушает `0.0.0.0:$PORT`.
* **Холодный старт.** Экземпляр создаётся при первом обращении — 2–10 секунд.
  Если нужна без холодного старта — «подготовленные экземпляры», но они
  тарифицируются всегда и съедают free tier.
* **Состояние не сохраняется.** Файловая система контейнера живёт в RAM:
  после остановки экземпляра рабочая папка `ws/` пуста. Панель работает как
  демо-стенд: каждый прогон начинается с нуля. Постоянное состояние — отдельная
  задача (Object Storage + выгрузка результатов).
* **Бюджет.** При 512 МБ RAM free tier (10 ГБ·час RAM в месяц) — это примерно
  **20 часов работы контейнера в месяц**. Экземпляр засыпает сам, но память
  в это время тарифицируется. Если панель открывают часто — либо меньше RAM,
  либо платный тариф.
* **Кнопка «Остановить» в контейнере отключена** — гасить сервер нельзя.
* **LLM-бэкенд** задаётся переменными ревизии:
  `DELPHI_LLM_BACKEND=openai`, `DELPHI_BASE_URL=https://api.minimax.io/v1`,
  `DELPHI_MODEL=MiniMax-M3.1-Flash`, `DELPHI_API_KEY=…`.
  Без ключа работает режим `bridge` — движок пишет запрос в очередь, отвечает оператор.

## 6. Обновить движок

```powershell
git pull
powershell -ExecutionPolicy Bypass -File .\deploy\развернуть-yandex.ps1 `
    -RegistryId <ID_реестра> -ServiceAccountId <ID_СА> -ContainerName delphi-panel
```

Новая ревизия становится активной автоматически.

## 7. Полезные команды

```powershell
yc serverless container list                     # контейнеры
yc serverless container get --name delphi-panel   # адрес и статус
yc serverless container revision list --name delphi-panel
yc serverless container logs --name delphi-panel --follow
yc serverless container delete --name delphi-panel --force
```

---

## Что дальше (по порядку)

1. **Постоянное состояние.** Результаты прогонов выгружать в Object Storage
   (S3-совместимый), витрина на GitHub Pages читает их оттуда.
2. **Бот-оператор.** Движок в режиме `bridge` ждёт ответ оператора — им может
   быть Telegram-бот, забирающий запрос из очереди (готовый шлюз: `delphi mcp`).
3. **Mini App.** Лицо продукта: витрина на Pages + живая панель в контейнере.

<#
.SYNOPSIS
    Разворачивает панель Delphi в Yandex Serverless Containers.

.DESCRIPTION
    Полный цикл: сборка образа → push в Yandex Container Registry →
    контейнер + ревизия → публичный доступ → проверка /healthz.

    Требуются установленные Docker и Yandex Cloud CLI (yc) с авторизованным
    профилем и платёжный аккаунт Yandex Cloud.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\развернуть-yandex.ps1 `
        -RegistryId crp9xxxx -ServiceAccountId ajeqnasj95o7xxxx -ContainerName delphi-panel

    Токен панели берётся из переменной окружения DELPHI_TOKEN.
#>
[CmdletBinding()]
param(
    [string]$RegistryId,
    [string]$Repository = 'delphi',
    [string]$ServiceAccountId,
    [string]$ContainerName = 'delphi-panel',
    [string]$Image,
    [string]$Tag = 'latest',
    [string]$Token = $env:DELPHI_TOKEN,
    [string]$Memory = '512M',
    [int]$Cores = 1,
    [string]$Timeout = '600s'
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot

function Step($text) { Write-Host "`n=== $text ===" -ForegroundColor Cyan }

# ── проверки ────────────────────────────────────────────────────────────────
Step 'Проверка инструментов'
foreach ($cmd in @('docker', 'yc')) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        throw "$cmd не найден. Установи: docker — https://docs.docker.com/desktop/install/windows-install/, yc — deploy\ДЕПЛОЙ-YANDEX.md"
    }
}
if (-not $RegistryId) { throw 'Нужен -RegistryId (ID реестра из yc container-registry registry list)' }
if (-not $ServiceAccountId) { throw 'Нужен -ServiceAccountId (ID сервисного аккаунта с ролями container-registry.images.pusher и puller)' }
if (-not $Image) { $Image = "cr.yandex.net/$RegistryId/$Repository" }

Push-Location $ProjectRoot
try {
    # ── образ ───────────────────────────────────────────────────────────────
    Step "Сборка образа $Image`:$Tag"
    docker build -t "$Image`:$Tag" .
    if ($LASTEXITCODE -ne 0) { throw 'docker build не удался' }

    Step 'Вход в реестр cr.yandex.net'
    Write-Host 'Потребуется логин и пароль сервисного аккаунта (docker login спросит сам).' -ForegroundColor Yellow
    docker login cr.yandex.net -u $ServiceAccountId --password-stdin
    if ($LASTEXITCODE -ne 0) { throw 'docker login не удался' }

    Step 'Загрузка образа в реестр'
    docker push "$Image`:$Tag"
    if ($LASTEXITCODE -ne 0) { throw 'docker push не удался' }

    # ── контейнер ───────────────────────────────────────────────────────────
    Step "Контейнер $ContainerName"
    $existing = yc serverless container list --format json | ConvertFrom-Json
    if ($existing | Where-Object { $_.name -eq $ContainerName }) {
        Write-Host "Контейнер $ContainerName уже есть — ревизию обновляем." -ForegroundColor Yellow
    }
    else {
        yc serverless container create --name $ContainerName
        if ($LASTEXITCODE -ne 0) { throw 'не удалось создать контейнер' }
    }

    Step 'Новая ревизия'
    $envArgs = @()
    if ($Token) {
        # поддержка --env зависит от версии CLI — проверяем справкой
        $help = yc serverless container revision deploy --help 2>&1 | Out-String
        if ($help -match '--env') {
            $envArgs = @('--env', "DELPHI_TOKEN=$Token")
            Write-Host 'Токен передан через --env.' -ForegroundColor Green
        }
        else {
            Write-Host 'Этот CLI не знает --env: задай DELPHI_TOKEN в консоли (вкладка «Редактор» ревизии) или пересобери образ с ENV.' -ForegroundColor Yellow
        }
    }
    else {
        Write-Host 'DELPHI_TOKEN не задан — панель будет открыта всем, кто знает адрес.' -ForegroundColor Yellow
    }

    yc serverless container revision deploy `
        --container-name $ContainerName `
        --image "$Image`:$Tag" `
        --cores $Cores `
        --memory $Memory `
        --execution-timeout $Timeout `
        --service-account-id $ServiceAccountId `
        @envArgs
    if ($LASTEXITCODE -ne 0) { throw 'не удалось задеплоить ревизию' }

    Step 'Публичный доступ (вызов без IAM-токена)'
    yc serverless container allow-unauthenticated-invoke $ContainerName

    Step 'Адрес и проверка'
    $info = yc serverless container get --name $ContainerName --format json | ConvertFrom-Json
    $url = $info.url
    Write-Host "Панель: $url" -ForegroundColor Green
    if ($Token) { Write-Host "С токеном: $url`?token=$Token" -ForegroundColor Green }
    Start-Sleep -Seconds 5
    try {
        $health = Invoke-WebRequest -Uri "$($url.TrimEnd('/'))/healthz" -UseBasicParsing -TimeoutSec 30
        Write-Host "healthz: $($health.StatusCode) $($health.Content)" -ForegroundColor Green
    }
    catch {
        Write-Host "healthz не ответил: $($_.Exception.Message) — это обычно холодный старт, попробуй ещё раз через минуту." -ForegroundColor Yellow
    }
}
finally {
    Pop-Location
}

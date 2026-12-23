# ReviewX

Сервис автоматического ревью изменений Python-кода. Маршрут `GET /health` проверяет работоспособность, а `POST /api/review` принимает unified diff и возвращает замечания. Контракт описан в [ТЗ](docs/TASK.md) и [проектной документации](docs/DESIGN.md). [Итоговый отчёт](docs/REPORT.md) содержит результаты проверок и замеры производительности.

## Локальный запуск

Понадобятся uv и Python 3.12 или новее. В `.python-version` для разработки выбран Python 3.14. Чтобы использовать 3.12, задайте `UV_PYTHON=3.12` в окружении.

```bash
uv sync --locked
uv run uvicorn reviewx.main:create_app --factory --reload --no-access-log
```

В другом терминале выполните `curl http://127.0.0.1:8000/health`. Ожидается ответ `{"status":"ok"}`. Документация API доступна по адресу http://127.0.0.1:8000/docs.

## Локальный веб-демо

Из корня проекта запустите API и страницу демо одной командой.

```bash
docker compose up --build -d
```

Откройте http://localhost:5500. API доступен на http://localhost:8000, документация — на http://localhost:8000/docs. Compose дождётся проверки здоровья API перед запуском страницы. Ключ провайдера вводится на странице при каждом запросе. Для ревью контейнеру нужен доступ к API выбранного провайдера.

```bash
docker compose ps
docker compose logs -f
docker compose down
```

Порты 8000 и 5500 должны быть свободны. Если API уже запущен отдельно на порту 8000, остановите тот контейнер перед запуском Compose. Страница находится в `demo/index.html` и обновляется при перезагрузке браузера. По умолчанию API разрешает запросы с `http://localhost:5500` и `http://127.0.0.1:5500`.

Для дополнительного адреса страницы задайте список разрешённых источников в формате JSON перед запуском API или Compose.

```bash
export REVIEW_CORS_ORIGINS='["http://localhost:5500","http://127.0.0.1:5500","http://localhost:5173"]'
```

При открытии HTML через `file://` браузер обычно передаёт источник `null`, который по умолчанию не разрешён. Если страница скачивает diff по внешней ссылке, сервер этой ссылки также должен разрешать CORS для страницы.

## Запуск в Docker

Из корня проекта соберите образ и запустите API на локальном порту 8000.

```bash
docker build -t localhost/reviewx:dev .
docker run --rm --read-only -p 127.0.0.1:8000:8000 localhost/reviewx:dev
```

Контейнер запускается от UID и GID 10001. В итоговый слой копируется виртуальное окружение с установленным пакетом и рабочими зависимостями. Встроенный `HEALTHCHECK` обращается к `/health`. Для передачи настроек используйте параметры `docker run -e`, например `-e REVIEW_MAX_CONCURRENCY=2`. Для реального ревью контейнеру нужен сетевой доступ к выбранному провайдеру.

Если команда `docker` запускает Podman, для сохранения `HEALTHCHECK` используйте `podman build --format docker -t localhost/reviewx:dev .`.

## Пример ревью

Запустите пример во втором терминале из корня проекта. Укажите провайдера и доступную модель, затем введите ключ в скрытом приглашении. Пример отправляет тестовый diff выбранному провайдеру. Вызов может быть платным.

```bash
export PROVIDER=gemini
export MODEL=your-model-id
uv run python - <<'PYTHON'
import os
from getpass import getpass

import httpx

payload = {
    "diff": "--- /dev/null\n+++ b/app.py\n@@ -0,0 +1,2 @@\n+def divide(a, b):\n+    return a / b\n",
    "provider": os.environ["PROVIDER"],
    "model": os.environ["MODEL"],
    "api_key": getpass("API-ключ: "),
}
response = httpx.post(
    "http://127.0.0.1:8000/api/review", json=payload, timeout=310, trust_env=False
)
print(response.status_code, response.json())
PYTHON
```

Сервис отклоняет запрос с HTTP 422, если ключ встречается в тексте diff или имени модели. Если провайдер повторил ключ в ответе, ревью завершается с HTTP 502 без повторной отправки этого ответа.

Ответ содержит `comments`, `annotated_diff`, `risk_score` и `meta`. Оценка риска зависит от серьёзности и уверенности замечаний. Поле `language` по умолчанию равно `python`. Для ошибок используйте `error.code` и `error.message`. [Список кодов и примеры JSON](docs/DESIGN.md#41-http-api).

## Настройки

Приложение читает [настройки](docs/DESIGN.md#51-настройки) из окружения при запуске. Чтобы изменить размер части, параллелизм и один вес риска, задайте переменные перед запуском сервера.

```bash
export REVIEW_MAX_CHUNK_BYTES=64000
export REVIEW_MAX_CONCURRENCY=2
export REVIEW_RISK_WEIGHTS__HIGH=0.4
```

При недопустимом значении приложение завершит запуск с ошибкой. Ключ провайдера передаётся только в запросе на ревью.

## Провайдеры LLM

В поле `model` указывается идентификатор модели, доступной по ключу выбранного провайдера.

| `provider` | API | Что передавать в `api_key` |
|---|---|---|
| `openai` | [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) | Ключ OpenAI API для модели GPT с поддержкой JSON mode |
| `gemini` | [Google Gemini, совместимый с OpenAI API](https://ai.google.dev/gemini-api/docs/openai) | Ключ Gemini API |
| `anthropic` | [Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create) | Ключ Anthropic API |

Для GPT нужен [доступ к OpenAI API](https://developers.openai.com/api/docs/quickstart). Подписка ChatGPT и использование API оплачиваются отдельно. Для Gemini запросы идут непосредственно в Google. В тестах используются фиктивные ключи и HTTP-ответы.

## Логи и OpenTelemetry

В ответе сервиса заголовок `X-Request-ID` содержит новый идентификатор запроса. Найдите его в логе ReviewX по полю `request_id`. Поле `trace_id` связывает запись с трассой. При наличии корректного заголовка W3C `traceparent` сервис продолжает входящую трассу. По умолчанию в лог попадают итоговые записи запросов. Для подробностей по этапам задайте `REVIEW_LOG_LEVEL=DEBUG`. Флаг `--no-access-log` отключает отдельный журнал URL в Uvicorn.

Без настроенного адреса коллектора экспорт отключён. Для экспорта трасс и метрик по OTLP/HTTP с Protobuf задайте перед запуском сервиса

```bash
export OTEL_SERVICE_NAME=reviewx
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

SDK добавит к общему адресу пути `/v1/traces` и `/v1/metrics`. Если нужны разные адреса или только один сигнал, уберите общую переменную и задайте полный URL в `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` или `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT`. Приложение завершает экспорт при штатной остановке.

| Метрика | Содержание | Метки |
|---|---|---|
| `reviewx.http.requests` | Число HTTP-запросов | `route`, `status` |
| `reviewx.llm.duration` | Гистограмма длительности отдельных вызовов LLM в секундах | `provider`, `outcome` |
| `reviewx.llm.retries` | Число фактически начатых повторов | `provider`, `reason` |

Трасса ревью включает разбор, разбиение, обработку каждой части, обращения к провайдеру, проверку ответа, оценку риска и разметку. Код, ключи, названия файлов, идентификатор модели и тела ответов не записываются в телеметрию ReviewX.

## Проверки

Для нового клона выполните следующие команды при установленном `uv` в `PATH`.

```bash
uv sync --locked
uv run --locked pre-commit install
uv run --locked pre-commit run --all-files
```

Перед каждым коммитом запускаются Ruff, проверка типов и тесты с контролем покрытия. Файлы автоматически не исправляются. Docker для обычного коммита не требуется. Чтобы собрать и проверить образ отдельно, выполните

```bash
uv run --locked pre-commit run docker --hook-stage manual --all-files
```

[Скрипт проверки](scripts/check-image.sh) запускает временный контейнер с файловой системой только для чтения и без внешней сети, проверяет UID, ответ `/health`, заголовок `X-Request-ID` и наличие `POST /api/review` в OpenAPI. После проверки контейнер останавливается.

[GitHub Actions](.github/workflows/ci.yml) запускает те же проверки при push, в pull request и вручную. После успешных проверок на Python 3.12 и 3.14 отдельное задание собирает и проверяет образ. Публикация в реестр отключена.

Отдельные проверки можно запустить так.

```bash
uv run ruff check
uv run ruff format --check
uv run mypy --strict
uv run pytest
```

Тесты обращаются к приложению через ASGI в памяти. pytest-socket блокирует сетевые подключения. Минимальное покрытие строк пакета `reviewx` составляет 80 %.

### Производительность

Для проверки NFR-4 выполните `uv run --locked python scripts/benchmark.py`. Скрипт измеряет разбор, разбиение, расчёт риска и разметку шести патчей по 500 000 байт. Ключ и сетевой доступ к LLM не требуются. [Методика и результаты](docs/REPORT.md#производительность).

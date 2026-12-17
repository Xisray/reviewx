# ReviewX

Сервис автоматического ревью изменений Python-кода. Маршрут `GET /health` проверяет работоспособность, а `POST /api/review` принимает unified diff и возвращает замечания. Контракт описан в [ТЗ](docs/TASK.md) и [проектной документации](docs/DESIGN.md).

## Локальный запуск

Понадобятся uv и Python 3.12 или новее. В `.python-version` для разработки выбран Python 3.14. Чтобы использовать 3.12, задайте `UV_PYTHON=3.12` в окружении.

```bash
uv sync --locked
uv run uvicorn reviewx.main:create_app --factory --reload
```

В другом терминале выполните `curl http://127.0.0.1:8000/health`. Ожидается ответ `{"status":"ok"}`. Документация API доступна по адресу http://127.0.0.1:8000/docs.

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

## Проверки

```bash
uv run ruff check
uv run ruff format --check
uv run mypy --strict
uv run pytest
```

Тесты обращаются к приложению через ASGI в памяти. pytest-socket блокирует сетевые подключения. Минимальное покрытие строк пакета `reviewx` составляет 80 %.

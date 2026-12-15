# ReviewX

Сервис автоматического ревью изменений Python-кода. Сейчас доступна проверка работоспособности `GET /health`. Контракт будущего `POST /api/review` описан в [ТЗ](docs/TASK.md) и [проектной документации](docs/DESIGN.md).

## Локальный запуск

Понадобятся uv и Python 3.12 или новее. В `.python-version` для разработки выбран Python 3.14. Чтобы использовать 3.12, задайте `UV_PYTHON=3.12` в окружении.

```bash
uv sync --locked
uv run uvicorn reviewx.main:create_app --factory --reload
```

В другом терминале выполните `curl http://127.0.0.1:8000/health`. Ожидается ответ `{"status":"ok"}`. Документация API доступна по адресу http://127.0.0.1:8000/docs.

## Настройки

Приложение читает [настройки](docs/DESIGN.md#51-настройки) из окружения при запуске. Чтобы изменить размер части, параллелизм и один вес риска, задайте переменные перед запуском сервера.

```bash
export REVIEW_MAX_CHUNK_BYTES=64000
export REVIEW_MAX_CONCURRENCY=2
export REVIEW_RISK_WEIGHTS__HIGH=0.4
```

При недопустимом значении приложение завершит запуск с ошибкой. Ключ провайдера передаётся только в запросе на ревью.

## Провайдеры LLM

Реализованы адаптеры для будущего `POST /api/review`. В поле `model` указывается идентификатор модели, доступной по ключу выбранного провайдера.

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

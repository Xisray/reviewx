# ReviewX

Сервис автоматического ревью изменений Python-кода. Сейчас доступна проверка работоспособности `GET /health`. Контракт будущего `POST /api/review` описан в [ТЗ](docs/TASK.md) и [проектной документации](docs/DESIGN.md).

## Локальный запуск

Понадобятся uv и Python 3.12 или новее. В `.python-version` для разработки выбран Python 3.14. Чтобы использовать 3.12, задайте `UV_PYTHON=3.12` в окружении.

```bash
uv sync --locked
uv run uvicorn reviewx.main:create_app --factory --reload
```

В другом терминале выполните `curl http://127.0.0.1:8000/health`. Ожидается ответ `{"status":"ok"}`. Документация API доступна по адресу http://127.0.0.1:8000/docs.

## Проверки

```bash
uv run ruff check
uv run ruff format --check
uv run mypy --strict
uv run pytest
```

Тесты обращаются к приложению через ASGI в памяти. pytest-socket блокирует сетевые подключения. Минимальное покрытие строк пакета `reviewx` составляет 80 %.

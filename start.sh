#!/usr/bin/env bash
# Запуск сервиса на macOS / Linux.
set -e
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
    echo "Создаю виртуальное окружение..."
    python3 -m venv .venv
    echo "Устанавливаю зависимости..."
    .venv/bin/python -m pip install --upgrade pip >/dev/null
    .venv/bin/python -m pip install -r requirements.txt
fi

exec .venv/bin/python run.py "$@"

#!/bin/zsh
cd "$(dirname "$0")"
exec "$HOME/.venvs/fairtoll/bin/uvicorn" app.main:app --host 0.0.0.0 --port 8402 "$@"

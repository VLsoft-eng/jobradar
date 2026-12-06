#!/usr/bin/env bash
# JobRadar — запуск одной командой: LLM-шлюз (мок или GLM) + CLI-агент.
#
# Ключи читаются из .env в корне репо (в git не попадает; шаблон — .env.example).
#
#   ./run.sh            авто-режим: есть OPENAI_API_KEY -> живой GLM, нет -> мок
#   ./run.sh --mock     принудительный мок (без ключей)
#   ./run.sh --real     живой провайдер (требует OPENAI_API_KEY)
#   ./run.sh --mcp extcal   остальные аргументы передаются в CLI как есть
#
# Шлюз поднимается в фоне (лог: data/gateway.log), после выхода из CLI — глушится.
set -euo pipefail
cd "$(dirname "$0")"

MODE="auto"
WEB=0
PLAIN=0
CLI_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --mock)  MODE="mock" ;;
    --real)  MODE="real" ;;
    --web)   WEB=1 ;;
    --plain) PLAIN=1 ;;
    --install) MODE="install" ;;
    *) CLI_ARGS+=("$arg") ;;
  esac
done

# --install: глобальная команда `jobradar` из любого каталога (обёртка в PATH)
if [ "$MODE" = "install" ]; then
  REPO_DIR="$(pwd)"
  INST=""
  for d in /opt/homebrew/bin /usr/local/bin "$HOME/.local/bin"; do
    [ -d "$d" ] || mkdir -p "$d" 2>/dev/null || continue
    if [ -w "$d" ]; then INST="$d"; break; fi
  done
  if [ -z "$INST" ]; then
    echo "run.sh: не нашёл записываемый каталог в PATH (/opt/homebrew/bin, /usr/local/bin, ~/.local/bin)"
    exit 1
  fi
  printf '#!/bin/bash\nexec "%s/run.sh" "$@"\n' "$REPO_DIR" > "$INST/jobradar"
  chmod +x "$INST/jobradar"
  echo "установлено: $INST/jobradar"
  echo "репозиторий: $REPO_DIR"
  echo "проверь из любого каталога: cd /tmp && jobradar --help"
  echo "  (если shell не видит команду — rehash / перезапусти терминал)"
  exit 0
fi

# --- настройки: .env (если есть) -> дефолты --------------------------------
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi
: "${JOBRAWARD_GATEWAY_KEY:=sk-jobradar-local}"   # dev-дефолт: шлюз локальный

if [ "$MODE" = "real" ] && [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "run.sh: --real требует OPENAI_API_KEY — заполни .env (шаблон: .env.example)"
  exit 1
fi
if [ "$MODE" = "auto" ]; then
  if [ -n "${OPENAI_API_KEY:-}" ]; then MODE="real"; else MODE="mock"; fi
fi
if [ -n "${OPENAI_API_KEY:-}" ] && [ -z "${OPENAI_API_BASE:-}" ]; then
  export OPENAI_API_BASE="https://api.z.ai/api/paas/v4"   # GLM по умолчанию
fi
export JOBRAWARD_GATEWAY_KEY

# --- интерпретатор ----------------------------------------------------------
if [ -x .venv/bin/python ]; then PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe
else PY=python3; fi

# --- шлюз в фоне ------------------------------------------------------------
GW_FLAGS=()
[ "$MODE" = "mock" ] && GW_FLAGS+=(--mock)
mkdir -p data
GW_LOG="data/gateway.log"

cleanup() {
  # глушим web-сервер и всё дерево шлюза (litellm CLI + его uvicorn-сервер)
  if [ -n "${WEB_PID:-}" ]; then
    pkill -P "$WEB_PID" 2>/dev/null || true
    kill "$WEB_PID" 2>/dev/null || true
  fi
  if [ -n "${GW_PID:-}" ]; then
    pkill -P "$GW_PID" 2>/dev/null || true
    kill "$GW_PID" 2>/dev/null || true
  fi
  for _ in 1 2 3 4 5; do
    curl -s -m 1 http://127.0.0.1:4000/health/liveliness >/dev/null 2>&1 || return 0
    sleep 1
  done
  pkill -f "litellm .*--port 4000" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "[run] шлюз: $MODE-режим (лог: $GW_LOG)"
# bash 3.2 (macOS) + set -u: пустой массив разворачиваем через идиому @+...
"$PY" -m platform_core.gateway.run_gateway "${GW_FLAGS[@]+"${GW_FLAGS[@]}"}" >"$GW_LOG" 2>&1 &
GW_PID=$!

ok=""
for _ in $(seq 1 60); do
  if curl -s http://127.0.0.1:4000/health/liveliness >/dev/null 2>&1; then ok=1; break; fi
  if ! kill -0 "$GW_PID" 2>/dev/null; then
    echo "run.sh: шлюз упал при старте — хвост $GW_LOG:" >&2
    tail -20 "$GW_LOG" >&2
    exit 1
  fi
  sleep 1
done
if [ -z "$ok" ]; then
  echo "run.sh: шлюз не поднялся за 60 с — смотри $GW_LOG" >&2
  exit 1
fi
echo "[run] шлюз жив: http://127.0.0.1:4000"

# --- агент: pretty-CLI (default) / --plain / web-оболочка -------------------
if [ "$WEB" = 1 ]; then
  echo "[run] web-оболочка: http://127.0.0.1:8080 (Ctrl+C — остановить всё)"
  "$PY" -m platform_core.interfaces.web_ui "${CLI_ARGS[@]+"${CLI_ARGS[@]}"}" &
  WEB_PID=$!
  wait "$WEB_PID" || true
elif [ "$PLAIN" = 1 ]; then
  echo "[run] CLI (plain): выход из CLI остановит шлюз"
  "$PY" -m platform_core.interfaces.cli --runner agent "${CLI_ARGS[@]+"${CLI_ARGS[@]}"}"
else
  echo "[run] CLI (pretty): выход из CLI остановит шлюз"
  "$PY" -m platform_core.interfaces.cli_pretty "${CLI_ARGS[@]+"${CLI_ARGS[@]}"}"
fi

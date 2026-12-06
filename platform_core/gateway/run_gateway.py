"""Лаунчер шлюза: `python -m platform_core.gateway.run_gateway [--mock] [--port N]`.

--mock — разработка/тесты без ключей: поднимает fake OpenAI (127.0.0.1:9101) и
LiteLLM-прокси с litellm.mock.config.yaml на 127.0.0.1:4000 (все маршруты — мок).
Без флага — реальный режим (litellm.config.yaml, нужны OPENAI_API_KEY/BASE).
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

GATEWAY_DIR = Path(__file__).resolve().parent
DEFAULT_PORT = 4000
FAKE_PORT = 9101

HEALTH_PATH = "/health/liveliness"


def litellm_cmd() -> list[str] | None:
    """Путь до CLI litellm: сначала рядом с интерпретатором (venv), потом PATH,
    затем `python -m litellm`. Не зависит от активации venv."""
    exe_dir = Path(sys.executable).parent
    candidates = [exe_dir / "litellm.exe", exe_dir / "litellm"]
    # macOS: venv/bin/python - симлинк на фреймворк-интерпретатор; resolve()
    # уводит поиск мимо venv/bin. Проверяем оба варианта пути.
    resolved_dir = Path(sys.executable).resolve().parent
    if resolved_dir != exe_dir:
        candidates += [resolved_dir / "litellm.exe", resolved_dir / "litellm"]
    which = shutil.which("litellm")
    if which:
        candidates.append(Path(which))
    for cand in candidates:
        if cand.is_file() and os.access(str(cand), os.X_OK):
            return [str(cand)]
    probe = subprocess.run([sys.executable, "-m", "litellm", "--help"],
                           capture_output=True, timeout=60)
    if probe.returncode == 0:
        return [sys.executable, "-m", "litellm"]
    return None


def _port_in_use(port: int, host: str = "0.0.0.0") -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return False
        except OSError:
            return True


def _wait_health(base_url: str, timeout_s: float = 60.0) -> bool:
    import httpx

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if httpx.get(base_url + HEALTH_PATH, timeout=2.0).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    return False


def run(*, mock: bool = False, port: int = DEFAULT_PORT) -> int:
    # v1.1 контракта: мастер-ключ обязателен (litellm без него не стартует).
    # Берём из env или генерируем сессионный и печатаем — dev-удобство.
    master_key = os.environ.get("JOBRAWARD_GATEWAY_KEY")
    generated = not master_key
    if generated:
        import secrets

        master_key = "sk-jobradar-" + secrets.token_hex(16)
    # WINDOWS: stdout дочернего litellm при перенаправлении в файл кодируется в
    # локали (cp1251) — баннер с эмодзи ронял старт (UnicodeEncodeError →
    # «Application startup failed»). PYTHONUTF8 форсирует UTF-8 на весь ребёнок.
    child_env = {**os.environ, "JOBRAWARD_GATEWAY_KEY": master_key, "PYTHONUTF8": "1"}

    if mock:
        from .fake_openai import FakeOpenAIServer

        fake = FakeOpenAIServer(port=FAKE_PORT)
        fake.start()
        print(f"[gateway] fake OpenAI: {fake.base_url} (мок-семантика contracts/gateway.md)")
        config = GATEWAY_DIR / "litellm.mock.config.yaml"
    else:
        fake = None
        config = GATEWAY_DIR / "litellm.config.yaml"
        if not os.environ.get("OPENAI_API_KEY"):
            print("[gateway] предупреждение: OPENAI_API_KEY не задан — реальные вызовы упадут;"
                  " для работы без ключей: --mock")

    base_url = f"http://127.0.0.1:{port}"
    cmd = litellm_cmd() + ["--config", str(config), "--port", str(port)]
    print(f"[gateway] LiteLLM-прокси: {base_url} ({'мок' if mock else 'реальный'} режим)")
    print(f"[gateway] команда: {' '.join(cmd)}")
    if generated:
        print(f"[gateway] сгенерирован сессионный мастер-ключ (положите его в JOBRAWARD_GATEWAY_KEY"
              f" клиента, чтобы ходить на шлюз): {master_key}")
    else:
        print("[gateway] мастер-ключ: из JOBRAWARD_GATEWAY_KEY")

    # fail-fast: порт занят (второй экземпляр или сирота с прошлого запуска) — иначе
    # health-поллинг лаунчера ответит про СУЖУЙ шлюз и все запросы уйдут не туда
    if _port_in_use(port):
        print(f"[gateway] ошибка: порт {port} уже занят — шлюз уже запущен "
              f"(или сирота с прошлого запуска).", file=sys.stderr)
        print("[gateway] прибить сироту: netstat -ano | findstr :"
              f"{port}  →  taskkill /F /T /PID <pid>", file=sys.stderr)
        if fake:
            fake.stop()
        return 1

    try:
        # собственная группа процессов: SIGTERM/kill по лаунчеру сможет убить
        # всё дерево (litellm CLI + его uvicorn-сервер), а не только CLI
        proxy = subprocess.Popen(cmd, env=child_env, start_new_session=True)
    except FileNotFoundError:
        print("[gateway] ошибка: litellm не найден — pip install 'litellm[proxy]'", file=sys.stderr)
        if fake:
            fake.stop()
        return 1

    def _shutdown(*_args) -> None:
        print("\n[gateway] остановка…")
        try:
            if hasattr(os, "killpg"):
                os.killpg(os.getpgid(proxy.pid), signal.SIGTERM)
            else:
                proxy.terminate()
        except (ProcessLookupError, PermissionError):
            pass

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    try:
        if _wait_health(base_url):
            print(f"[gateway] готов: {base_url}  (Ctrl+C — остановить)")
        else:
            print("[gateway] прокси не поднялся за 60 с — смотрите логи выше", file=sys.stderr)
        return proxy.wait()
    except KeyboardInterrupt:
        print("\n[gateway] остановка…")
    finally:
        _shutdown()
        try:
            proxy.wait(timeout=10)
        except subprocess.TimeoutExpired:
            if hasattr(os, "killpg"):
                try:
                    os.killpg(os.getpgid(proxy.pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            else:
                proxy.kill()
        if fake:
            fake.stop()
        print("[gateway] остановлен")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM-шлюз JobRadar (H1)")
    parser.add_argument("--mock", action="store_true", help="мок-режим без ключей (fake OpenAI)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    return run(mock=parser.parse_args(argv).mock, port=parser.parse_args(argv).port)


if __name__ == "__main__":
    raise SystemExit(main())

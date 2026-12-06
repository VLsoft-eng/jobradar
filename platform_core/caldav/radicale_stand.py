"""Локальный CalDAV-стенд Radicale (тесты B3 и ручная проверка cal-mcp).

Как модуль: ``python -m platform_core.caldav.radicale_stand [--port 5377]`` —
поднимает стенд, создаёт календарь и печатает параметры подключения.
Как библиотека: ``RadicaleStand`` из тестов.

Права htpasswd plain (как Яндекс.Календарь с app-password): без авторизации
Radicale отдаёт 401 (проверено эмпирически), календарь — вложенный путь
``/<user>/<name>/``: MKCALENDAR на корень принципала даёт 403.
"""

from __future__ import annotations

import argparse
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from platform_core.caldav.client import CalDAVClient

DEFAULT_USER, DEFAULT_PASSWORD = "jobradar", "secret"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class RadicaleStand:
    """Radicale на порту; календарь ``/<user>/<name>/`` создаётся отдельно.

    ``storage_dir`` — персистентное хранилище (main: repo/data/radicale-stand — события
    переживают перезапуск стенда); по умолчанию временный каталог (тесты — всегда
    чистое состояние).
    """

    def __init__(self, port: int | None = None, *, user: str = DEFAULT_USER,
                 password: str = DEFAULT_PASSWORD,
                 storage_dir: str | Path | None = None) -> None:
        self.port = port or _free_port()
        self.user = user
        self.password = password
        self.tmp = Path(tempfile.mkdtemp(prefix="radicale-"))
        storage = Path(storage_dir) if storage_dir else self.tmp / "storage"
        storage.mkdir(parents=True, exist_ok=True)
        (self.tmp / "users").write_text(f"{user}:{password}\n", encoding="utf-8")
        win_tmp = self.tmp.as_posix()
        win_storage = storage.resolve().as_posix()
        (self.tmp / "config").write_text(
            "[server]\n"
            f"hosts = 127.0.0.1:{self.port}\n"
            "[auth]\n"
            "type = htpasswd\n"
            f"htpasswd_filename = {win_tmp}/users\n"
            "htpasswd_encryption = plain\n"
            "[rights]\n"
            "type = authenticated\n"
            "[headers]\n"
            "Access-Control-Allow-Origin = *\n"
            "[storage]\n"
            "type = multifilesystem\n"
            f"filesystem_folder = {win_storage}\n",
            encoding="utf-8",
        )
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "radicale", "--config", str(self.tmp / "config")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self._wait_health()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def calendar_url(self) -> str:
        return f"{self.base_url}/{self.user}/personal/"

    def create_calendar(self, display_name: str = "Personal") -> int:
        return CalDAVClient.connect(self.calendar_url, self.user, self.password).create_calendar(
            self.calendar_url, display_name)

    def _wait_health(self) -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                response = httpx.get(self.base_url + "/", timeout=2)
                if response.status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            if self.proc.poll() is not None:
                raise RuntimeError("radicale упал при старте")
            time.sleep(0.3)
        raise RuntimeError("radicale не поднялся за 20 с")

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()

    def __enter__(self) -> "RadicaleStand":
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Локальный CalDAV-стенд для cal-mcp (B3)")
    parser.add_argument("--port", type=int, default=5377)
    parser.add_argument("--user", default=DEFAULT_USER)
    parser.add_argument("--password", default=DEFAULT_PASSWORD)
    parser.add_argument("--calendar", default="personal", help="имя календаря")
    args = parser.parse_args(argv)

    # персистентное хранилище: события переживают перезапуск стенда (удобно для показа)
    storage = Path(__file__).resolve().parents[2] / "data" / "radicale-stand"
    stand = RadicaleStand(args.port, user=args.user, password=args.password,
                          storage_dir=storage)
    status = stand.create_calendar(args.calendar)
    print("CalDAV-стенд запущен (Ctrl+C — остановить):")
    print(f"  URL:      {stand.calendar_url}")
    print(f"  логин:    {stand.user}")
    print(f"  пароль:   {stand.password}")
    print(f"  календарь: {'создан' if status == 201 else 'уже существовал'}")
    print("Для cal-mcp задайте env:")
    print(f"  CALDAV_URL={stand.calendar_url}")
    print(f"  CALDAV_USER={stand.user}")
    print(f"  CALDAV_PASSWORD={stand.password}")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nостановка…")
        stand.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# Контракт: CommandExecutor (C3 × H4) — v1.1

Канон — исполняемый [command_executor.py](command_executor.py); эта спека описывает семантику.
Исполнение shell-команд для тулов ядра. Два бэкенда под одним интерфейсом; выбор —
конфиг, не код (PRD §11.0: Р1 — `local`, Р2 — `docker`).

## Интерфейс (канон, Python)

```python
@dataclass
class CommandResult:
    exit_code: int          # -1 при таймауте
    stdout: str
    stderr: str
    duration_ms: float
    backend: str            # "local" | "docker"
    timed_out: bool = False

class CommandExecutor(Protocol):
    backend: str
    def execute(self, command: str, *, cwd: str | None = None,
                timeout_s: float = 60.0, env: dict | None = None) -> CommandResult: ...
```

Метод называется `execute` (v1.1; в спеке v1.0 Р2 был `run` — реализаций ещё не было).

## Семантика

- `timeout_s` — жёсткий лимит: по истечении процесс убивается, `exit_code = -1`,
  `timed_out = True`, в `stderr` — сообщение о таймауте.
- Метод не бросает исключение на ненулевом exit-коде; исключение — только инфраструктурный сбой.
- Вывод декодируется как UTF-8 с заменой некорректных байтов; оба потока капятся
  реализацией разумным лимитом (рекомендация: 1 МБ на поток), чтобы тул агента не
  съел контекст.
- `cwd` — рабочий каталог; для `docker` — путь внутри примонтированного volume
  (отображение host↔container решает реализация Р2, конфигом).
- Возврат каретки `\r` из вывода Windows-команд срезается реализацией.

## Бэкенды

| Backend | Владелец | Где исполняет | Тикет |
|---|---|---|---|
| `local` | Р1 | хост: pwsh 7+ на Windows / bash на Linux | C3 |
| `docker` | Р2 | контейнер (Linux/bash), volume с базой знаний | H4 |

Подтверждение опасных команд (gating) — уровень выше (тул ядра), не здесь.

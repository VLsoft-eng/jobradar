# Контракт: CommandExecutor (C3 × H4) — v1.0, заморожен 2026-12-04

Исполнение shell-команд для тулов ядра. Два бэкенда под одним интерфейсом; выбор —
конфиг, не код (PRD §11.0: Р1 — `local`, Р2 — `docker`).

## Интерфейс (Protocol)

```python
@dataclass
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    backend: str          # "local" | "docker"

class CommandExecutor(Protocol):
    def run(self, command: str, *, cwd: str | None = None,
            timeout_s: float = 60.0, env: dict[str, str] | None = None) -> CommandResult: ...
```

## Семантика

- `timeout_s` — жёсткий лимит: по истечении процесс убивается, `exit_code = -1`,
  в `stderr` — сообщение о таймауте.
- Вывод декодируется как UTF-8 c заменой некорректных байтов; оба потока капятся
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

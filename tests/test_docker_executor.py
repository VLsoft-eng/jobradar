"""H4: DockerCommandExecutor — аргументы docker, таймаут-kill, caps, jail cwd.

Юниты против инъектированного runner'а (демон не нужен); интеграция —
``-m docker`` (пропускается без движка): команды агента исполняются ТОЛЬКО
внутри контейнера (DoD).
"""

from __future__ import annotations

import subprocess
import unittest
from dataclasses import dataclass
from pathlib import Path

from platform_core.executors.docker_executor import (DockerCommandExecutor,
                                                     daemon_available)


@dataclass
class FakeCompleted:
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""


class ArgCapture:
    """Fake runner: запоминает argv и возвращает canned-результат."""

    def __init__(self, result: FakeCompleted | Exception):
        self.result = result
        self.calls: list[tuple[list, float]] = []

    def __call__(self, argv: list, timeout_s: float):
        self.calls.append((argv, timeout_s))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def make_executor(tmp_path: Path, capture: ArgCapture) -> DockerCommandExecutor:
    return DockerCommandExecutor(tmp_path, runner=capture, kill_runner=ArgCapture(FakeCompleted()))


class DockerArgsTest(unittest.TestCase):
    def test_run_flags_volume_env_network(self):
        capture = ArgCapture(FakeCompleted(stdout="ok"))
        executor = make_executor(Path("C:/ws/root").resolve(), capture)
        result = executor.execute("echo hi", cwd="kb/docs", timeout_s=5,
                                  env={"FOO": "bar"})

        argv = capture.calls[0][0]
        self.assertEqual(result.backend, "docker")
        self.assertEqual(result.exit_code, 0)
        self.assertIn("run", argv)
        volume = argv[argv.index("-v") + 1]
        self.assertIn("/workspace", volume)                      # монтирование базы знаний
        self.assertIn("C:/ws/root".lower(), volume.lower())      # хост-корень воркспейса
        self.assertEqual(argv[argv.index("-w") + 1], "/workspace/kb/docs")  # jail внутри volume
        self.assertEqual(argv[argv.index("--network") + 1], "none")  # песочница: сеть по умолчанию off
        self.assertIn("FOO=bar", argv)
        self.assertEqual(argv[-3:-1], ["bash", "-c"])  # ... image bash -c command

    def test_timeout_kills_container_and_reports(self):
        capture = ArgCapture(subprocess.TimeoutExpired(cmd="docker", timeout=1))
        executor = make_executor(Path(".").resolve(), capture)
        result = executor.execute("sleep 100", timeout_s=2)
        self.assertEqual(result.exit_code, -1)
        self.assertTrue(result.timed_out)
        self.assertIn("timeout", result.stderr)
        kill_argv = executor._kill_runner.calls[0][0]            # контейнер убит по имени
        self.assertIn("kill", kill_argv)

    def test_output_cap_and_cr_strip(self):
        capture = ArgCapture(FakeCompleted(stdout="a\r\nb" + "x" * 2_000_000))
        executor = make_executor(Path(".").resolve(), capture)
        result = executor.execute("cat big")
        self.assertNotIn("\r", result.stdout)
        self.assertEqual(len(result.stdout), executor.max_output)


class FactoryTest(unittest.TestCase):
    def test_backend_by_env(self):
        import os

        from platform_core.executors.factory import make_executor

        os.environ["JOBRADAR_EXECUTOR_BACKEND"] = "docker"
        try:
            executor = make_executor(self.root if hasattr(self, "root") else Path("."))
            self.assertEqual(executor.backend, "docker")
        finally:
            os.environ.pop("JOBRADAR_EXECUTOR_BACKEND", None)

        os.environ["JOBRADAR_EXECUTOR_BACKEND"] = "local"
        try:
            executor = make_executor(Path("."))
            self.assertEqual(executor.backend, "local")
        finally:
            os.environ.pop("JOBRADAR_EXECUTOR_BACKEND", None)


@unittest.skipUnless(daemon_available(), "docker daemon недоступен")
class DockerIntegrationTest(unittest.TestCase):
    """DoD H4: команды агента исполняются только внутри контейнера (Linux/bash)."""

    def setUp(self):
        self.root = Path(__file__).resolve().parents[1]  # репо = воркспейс (база знаний внутри)
        self.executor = DockerCommandExecutor(self.root)

    def test_command_runs_inside_container(self):
        result = self.executor.execute("uname -s && bash -c 'echo $0'")
        self.assertEqual(result.exit_code, 0, result.stderr)
        self.assertIn("Linux", result.stdout)  # хост — Windows: значит, исполнилось в контейнере

    def test_cwd_jail_and_env(self):
        (self.root / "data" / "sandbox-probe").mkdir(exist_ok=True)
        result = self.executor.execute("pwd", cwd="data/sandbox-probe")
        self.assertEqual(result.exit_code, 0)
        self.assertIn("/workspace/data/sandbox-probe", result.stdout)

        result = self.executor.execute("echo $JOB", env={"JOB": "vacancy"})
        self.assertIn("vacancy", result.stdout)

    def test_hard_timeout(self):
        result = self.executor.execute("sleep 30", timeout_s=3)
        self.assertEqual(result.exit_code, -1)
        self.assertTrue(result.timed_out)


if __name__ == "__main__":
    unittest.main()

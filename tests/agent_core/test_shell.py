"""Shell tool + local executor tests (ticket C3).

DoD "одна команда исполняется в обоих бэкендах": same command through the
real ``local`` backend and a contract-conforming ``docker`` fake (R2's H4
is the real one; the fake here proves the tool is backend-agnostic).
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agent_core.executors.local import LocalCommandExecutor
from agent_core.tools.registry import ToolRegistry
from agent_core.tools.shell import ShellTool, find_dangerous_patterns, register_shell_tool
from contracts.command_executor import CommandResult


class FakeDockerExecutor:
    """Contract-conforming stand-in for R2's H4 docker backend."""

    backend = "docker"

    def __init__(self):
        self.commands = []

    def execute(self, command, *, cwd=None, timeout_s=60.0, env=None):
        self.commands.append(command)
        return CommandResult(exit_code=0, stdout=f"docker:{command}\n", stderr="", duration_ms=5.0, backend=self.backend)


class LocalExecutorTest(unittest.TestCase):
    def setUp(self):
        self.executor = LocalCommandExecutor(max_output=200)

    @unittest.skipIf(os.name == "nt", "bash-specific assertions")
    def test_echo_success(self):
        result = self.executor.execute("echo hello")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout.strip(), "hello")
        self.assertEqual(result.backend, "local")
        self.assertGreaterEqual(result.duration_ms, 0.0)
        self.assertFalse(result.timed_out)

    @unittest.skipIf(os.name == "nt", "bash-specific assertions")
    def test_nonzero_exit_does_not_raise(self):
        result = self.executor.execute("echo boom >&2; exit 2")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("boom", result.stderr)

    @unittest.skipIf(os.name == "nt", "bash-specific assertions")
    def test_carriage_returns_stripped(self):
        result = self.executor.execute("printf 'a\\r\\nb'")
        self.assertEqual(result.stdout, "a\nb")

    @unittest.skipIf(os.name == "nt", "bash-specific assertions")
    def test_env_merged_with_os_environ(self):
        result = self.executor.execute("echo $JOBRADAR_TEST_VAR", env={"JOBRADAR_TEST_VAR": "42"})
        self.assertIn("42", result.stdout)

    def test_timeout_kills_process(self):
        result = self.executor.execute("sleep 5" if os.name != "nt" else "Start-Sleep 5", timeout_s=0.3)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.exit_code, -1)
        self.assertIn("timeout", result.stderr)

    @unittest.skipIf(os.name == "nt", "bash-specific assertions")
    def test_output_capped(self):
        result = self.executor.execute("yes | head -c 5000")
        self.assertLessEqual(len(result.stdout), 300)
        self.assertIn("truncated", result.stdout)

    def test_cwd_passed(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.executor.execute("pwd" if os.name != "nt" else "Get-Location", cwd=tmp)
            self.assertIn(tmp, result.stdout)


class ShellToolTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.executor = LocalCommandExecutor()
        self.tool = ShellTool(self.executor, workspace_root=self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_run_formats_result(self):
        if os.name == "nt":
            self.skipTest("bash-specific assertions")
        out = self.tool.run("echo hi")
        self.assertIn("exit=0", out)
        self.assertIn("backend=local", out)
        self.assertIn("hi", out)

    def test_dangerous_blocked_without_confirm(self):
        self.assertIn("BLOCKED", self.tool.run("rm -rf /tmp/whatever"))
        self.assertIn("BLOCKED", self.tool.run("sudo apt install x"))

    def test_dangerous_runs_with_confirmation(self):
        tool = ShellTool(self.executor, workspace_root=self.root, confirm=lambda cmd, m: True)
        out = tool.run("echo shutdown plan")  # harmless payload behind the trigger word
        self.assertIn("exit=0", out)
        # pwsh echo выводит аргументы построчно, bash — в одну строку: проверяем слова
        self.assertIn("shutdown", out)
        self.assertIn("plan", out)

    def test_cwd_jail(self):
        self.assertIn("Error", self.tool.run("echo x", cwd="../outside"))
        out = self.tool.run("pwd" if os.name != "nt" else "Get-Location", cwd=".")
        self.assertIn(str(self.root), out)

    def test_pattern_detection(self):
        self.assertIn("rm -rf", find_dangerous_patterns("rm -rf /"))
        self.assertIn("force push", find_dangerous_patterns("git push origin main --force"))
        self.assertEqual(find_dangerous_patterns("echo fine"), [])

    def test_registry_integration(self):
        registry = ToolRegistry()
        register_shell_tool(registry, self.executor, workspace_root=self.root)
        result, ok = registry.execute("shell", '{"command": "echo reg", "timeout_s": 5}')
        self.assertTrue(ok)
        self.assertIn("reg", result)
        result, _ = registry.execute("shell", '{"command": "rm -rf /"}')
        self.assertIn("BLOCKED", result)

    def test_dod_same_command_both_backends(self):
        """DoD C3: одна команда исполняется в обоих бэкендах."""
        registry = ToolRegistry()
        register_shell_tool(registry, self.executor, workspace_root=self.root)
        out_local, _ = registry.execute("shell", '{"command": "echo both"}')

        fake_docker = FakeDockerExecutor()
        registry_docker = ToolRegistry()
        register_shell_tool(registry_docker, fake_docker, workspace_root=self.root)
        out_docker, _ = registry_docker.execute("shell", '{"command": "echo both"}')

        self.assertIn("backend=local", out_local)
        self.assertIn("backend=docker", out_docker)
        self.assertEqual(fake_docker.commands, ["echo both"])


if __name__ == "__main__":
    unittest.main()

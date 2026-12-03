"""H3: интерфейсы — CLI и Telegram-бот поверх общей памяти и очереди задач.

Общий контекст: один SQLiteSessionStore + один TaskQueue + один AgentRunner
(контракт contracts/agent_runner.md; до слияния C1 — EchoRunner-заглушка §11.0).
"""

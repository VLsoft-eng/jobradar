"""Frozen contracts between agent_core (R1) and platform (R2). See README.md."""
from contracts.agent_runner import EVENT_ASSISTANT_MESSAGE, EVENT_ERROR, EVENT_FINAL_ANSWER, \
    EVENT_START, EVENT_TOOL_CALL_FINISHED, EVENT_TOOL_CALL_STARTED, RunnerEvent
from contracts.command_executor import CommandExecutor, CommandResult
from contracts.llm import ChatMessage, ChatResponse, FunctionCall, ToolCall, ToolDef, Usage
from contracts.session_store import SessionInfo, SessionStore
from contracts.tools import ToolHandler

__all__ = [
    "EVENT_ASSISTANT_MESSAGE",
    "EVENT_ERROR",
    "EVENT_FINAL_ANSWER",
    "EVENT_START",
    "EVENT_TOOL_CALL_FINISHED",
    "EVENT_TOOL_CALL_STARTED",
    "AgentRunner",
    "ChatMessage",
    "ChatResponse",
    "CommandExecutor",
    "CommandResult",
    "FunctionCall",
    "RunnerEvent",
    "SessionInfo",
    "SessionStore",
    "ToolCall",
    "ToolDef",
    "ToolHandler",
    "Usage",
]

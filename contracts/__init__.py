"""Frozen contracts between agent_core (R1) and platform_core (R2). See README.md."""
from contracts.agent_runner import (
    EVENT_ERROR,
    EVENT_RUN_FINISHED,
    EVENT_START,
    EVENT_TEXT_DELTA,
    EVENT_TOOL_CALL_FINISHED,
    EVENT_TOOL_CALL_STARTED,
    AgentRunner,
)
from contracts.command_executor import CommandExecutor, CommandResult
from contracts.llm import (
    ChatMessage,
    ChatResponse,
    FunctionCall,
    ToolCall,
    ToolDef,
    Usage,
    entry_to_message,
    message_to_entry,
)
from contracts.session_store import SessionStore
from contracts.tools import ToolHandler

__all__ = [
    "AgentRunner",
    "EVENT_ERROR",
    "EVENT_RUN_FINISHED",
    "EVENT_START",
    "EVENT_TEXT_DELTA",
    "EVENT_TOOL_CALL_FINISHED",
    "EVENT_TOOL_CALL_STARTED",
    "ChatMessage",
    "ChatResponse",
    "CommandExecutor",
    "CommandResult",
    "FunctionCall",
    "SessionStore",
    "ToolCall",
    "ToolDef",
    "ToolHandler",
    "Usage",
    "entry_to_message",
    "message_to_entry",
]

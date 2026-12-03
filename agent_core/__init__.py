"""JobRadar agent core (owner: R1).

Agent loop with native tool calling, tool registry, gateway clients,
in-memory session store and the AgentRunner implementation.
See docs/job-radar-prd.md (tickets C1-C5) and contracts/.
"""
from agent_core.loop import AgentLoop, LoopConfig, LoopLimitExceeded, LoopResult
from agent_core.llm.client import LLMError, OpenAICompatClient
from agent_core.llm.mock import MockGateway
from agent_core.memory.in_memory import InMemorySessionStore
from agent_core.runner import CoreAgentRunner
from agent_core.tools.registry import ToolRegistry

__version__ = "0.1.0"

__all__ = [
    "AgentLoop",
    "CoreAgentRunner",
    "InMemorySessionStore",
    "LLMError",
    "LoopConfig",
    "LoopLimitExceeded",
    "LoopResult",
    "MockGateway",
    "OpenAICompatClient",
    "ToolRegistry",
]

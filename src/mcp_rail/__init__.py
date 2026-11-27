"""mcp-rail: a minimal, stdlib-only MCP client and tool-calling agent loop.

Public surface:

- :class:`MCPClient` / :class:`MCPError`: stdio JSON-RPC 2.0 MCP transport.
- :class:`AgentLoop` / :class:`ModelError`: chat/completions tool-calling loop.
- :class:`Budget`, :class:`ToolNotAllowed`, :class:`BudgetExceeded`: run-time
  governance.
- :class:`Trace`, :class:`Step`: tracegate-format JSONL traces.
"""

from .traces import Trace, Step, STEP_TYPES
from .client import MCPClient, MCPError, extract_text
from .loop import AgentLoop, ModelError
from .budget import Budget, ToolNotAllowed, BudgetExceeded

__version__ = "0.1.0"

__all__ = [
    "Trace",
    "Step",
    "STEP_TYPES",
    "MCPClient",
    "MCPError",
    "extract_text",
    "AgentLoop",
    "ModelError",
    "Budget",
    "ToolNotAllowed",
    "BudgetExceeded",
    "__version__",
]

from typing import TypedDict, Any


class AgentState(TypedDict, total=False):
    user_id: str
    request_id: str
    user_input: str
    category: str
    retrieved_context: list[str]
    tool_outputs: list[dict[str, Any]]
    plan: str
    requires_approval: bool
    approval_status: str
    final_response: str
    error: str
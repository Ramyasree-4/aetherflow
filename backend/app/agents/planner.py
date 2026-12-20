from app.agents.state import AgentState


def create_plan(state: AgentState) -> dict:
    user_input = state.get("user_input", "")
    category = state.get("category", "general_support")
    context = state.get("retrieved_context", [])

    plan = f"""
Request: {user_input}

Category: {category}

Available knowledge:
{chr(10).join(context)}

Proposed actions:
1. Understand the employee request.
2. Review the available IT knowledge.
3. Identify the required support action.
4. Request approval if the action is sensitive.
5. Return the next steps to the employee.
"""

    requires_approval = category == "access_request"

    return {
        "plan": plan.strip(),
        "requires_approval": requires_approval,
    }
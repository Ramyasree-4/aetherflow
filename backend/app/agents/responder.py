from app.agents.state import AgentState


def generate_response(state: AgentState) -> dict:
    category = state.get("category", "general_support")
    plan = state.get("plan", "")
    requires_approval = state.get("requires_approval", False)

    if requires_approval:
        response = (
            "Your access request requires approval from an authorized "
            "manager before execution."
        )
    else:
        response = (
            f"Your request has been classified as '{category}'. "
            "The proposed support plan is ready for review."
        )

    return {
        "final_response": response,
        "plan": plan,
    }
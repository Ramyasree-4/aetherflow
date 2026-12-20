from app.agents.state import AgentState


def classify_request(state: AgentState) -> dict:
    user_input = state.get("user_input", "").lower()

    if any(word in user_input for word in ["password", "login", "account"]):
        category = "account_support"

    elif any(word in user_input for word in ["laptop", "computer", "software"]):
        category = "hardware_software"

    elif any(word in user_input for word in ["access", "permission", "approval"]):
        category = "access_request"

    else:
        category = "general_support"

    return {"category": category}
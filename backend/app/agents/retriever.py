from app.agents.state import AgentState


def retrieve_knowledge(state: AgentState) -> dict:
    category = state.get("category", "general_support")

    knowledge = {
        "account_support": [
            "Account access issues should be handled by the IT support team."
        ],
        "hardware_software": [
            "Hardware and software issues should be submitted as IT support requests."
        ],
        "access_request": [
            "Access requests require appropriate authorization."
        ],
        "general_support": [
            "General employee support requests are reviewed by the IT team."
        ],
    }

    return {
        "retrieved_context": knowledge.get(
            category, knowledge["general_support"]
        )
    }
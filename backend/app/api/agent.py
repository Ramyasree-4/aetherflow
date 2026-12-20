from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.agents.workflow import agent

router = APIRouter(prefix="/agent", tags=["AI Agent"])


class AgentRequest(BaseModel):
    user_input: str


@router.post("/run")
def run_agent(request: AgentRequest):
    try:
        result = agent.invoke({
            "user_input": request.user_input
        })

        return {
            "category": result.get("category"),
            "plan": result.get("plan"),
            "requires_approval": result.get("requires_approval"),
            "response": result.get("final_response"),
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Agent workflow failed."
        ) from error
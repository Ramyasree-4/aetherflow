
from sqlalchemy import text
from app.db.session import engine
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.agent import router as agent_router

app = FastAPI(
    title="AETHERFLOW API",
    description=(
        "Intelligent Enterprise Workflow Orchestration Platform "
        "powered by Agentic AI, RAG and Human-in-the-Loop Automation."
    ),
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register AI Agent API
app.include_router(agent_router)


@app.get("/")
async def root():
    return {
        "name": "AETHERFLOW",
        "message": "Intelligent Enterprise Workflow Orchestration Platform",
        "status": "running",
        "version": "0.1.0",
    }


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "aetherflow-backend",
    }


@app.get("/db-check")
def database_check():
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))

    return {
        "database": "connected",
        "status": "success",
    }
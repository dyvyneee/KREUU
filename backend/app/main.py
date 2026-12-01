
from fastapi import FastAPI

app = FastAPI(
    title="KREUU API",
    description="AI-powered collaborative communication platform",
    version="1.0.0"
)


@app.get("/")
async def home():
    return {
        "message": "Welcome to KREUU",
        "status": "Backend is running"
    }


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "KREUU Backend"
    }

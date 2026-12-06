from fastapi import FastAPI

from app.api.auth import router as auth_router


app = FastAPI(
    title="KREUU API",
    description="AI-powered collaborative communication platform",
    version="1.0.0"
)


# Register API routers
app.include_router(auth_router)


@app.get("/")
async def home():
    return {
        "message": "Welcome to KREUU"
    }


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "KREUU Backend"
    }
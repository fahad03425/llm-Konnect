
from fastapi import FastAPI
from app.core.config import settings

# Register all domain-specific schema packs (such as Pharmacy)
# when the application starts.
import app.schema

# Import the main API routes for the application.
from app.api import routes

# Initialize the FastAPI application with project name and version.
app = FastAPI(title=settings.app_name, version="0.1.0")

# Register the application's API endpoints.
app.include_router(routes.router)


# Root endpoint providing a welcome message and Swagger UI location.
@app.get("/")
def read_root():
    return {"message": "Welcome to LLM-Konnect API. Visit /docs for Swagger UI."}


# Health check endpoint to verify that the API is running.
@app.get("/api/health")
def health():
    return {"status": "ok", "app": settings.app_name}

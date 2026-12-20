from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.children import router as children_router
from app.api.log_entries import router as log_entries_router
from app.api.readings import router as readings_router
from app.api.sharing import router as sharing_router
from app.api.users import router as users_router
from app.core.database import engine
from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

app = FastAPI(
    title="Diabetes AI Assistant API",
    description="Backend API for the Diabetes AI Assistant application.",
    version="1.0.0",
)

app.include_router(auth_router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(users_router, prefix="/api/v1/users", tags=["users"])
app.include_router(sharing_router, prefix="/api/v1", tags=["sharing"])
app.include_router(children_router, prefix="/api/v1/children", tags=["children"])
app.include_router(readings_router, prefix="/api/v1", tags=["readings"])
app.include_router(log_entries_router, prefix="/api/v1", tags=["log-entries"])
app.include_router(admin_router, prefix="/api/v1/admin", tags=["admin"])


@app.get("/")
def root():
    return {
        "message": "Diabetes AI Assistant API is running",
        "status": "healthy",
    }


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/health/db")
def database_health_check():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

        return {
            "status": "connected",
            "database": "PostgreSQL",
        }

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Database connection failed",
        )

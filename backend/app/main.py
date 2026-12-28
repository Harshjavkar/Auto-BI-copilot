"""FastAPI application entry point."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .core.config import get_settings
from .core.db import init_db, reset_session_factory
from .core.errors import install_error_handlers
from .routers import chat, cleaning, datasets, insights, llm, reports
from .schemas import HealthResponse


def create_app(settings=None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Auto-BI Copilot", version="0.1.0")

    install_error_handlers(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(datasets.router, prefix="/api")
    app.include_router(llm.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")
    app.include_router(insights.router, prefix="/api")
    app.include_router(reports.router, prefix="/api")
    app.include_router(cleaning.router, prefix="/api")

    @app.get("/health", response_model=HealthResponse, tags=["health"])
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    reset_session_factory(settings)
    init_db(settings)
    return app


app = create_app()

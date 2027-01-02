from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.auth.router import router as auth_router
from app.clients.router import router as clients_router
from app.config import AuthSettings, DatabaseSettings, StorageSettings
from app.db.session import create_db_engine, create_session_factory
from app.documents.router import documents_read_router
from app.documents.router import router as documents_router
from app.invoices.router import router as invoices_router
from app.organizations.router import router as organizations_router
from app.storage.local import LocalStorageBackend


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Manage runtime database engine lifecycle without connecting at import time."""
    if getattr(application.state, "auth_settings", None) is None:
        application.state.auth_settings = AuthSettings.from_env()
    if getattr(application.state, "storage_backend", None) is None:
        storage_settings = StorageSettings.from_env()
        application.state.storage_backend = LocalStorageBackend(
            root_dir=storage_settings.local_storage_root,
            max_size_bytes=storage_settings.max_upload_size_bytes,
        )

    if getattr(application.state, "session_factory", None) is not None:
        yield
        return

    settings = DatabaseSettings.from_env()
    engine = create_db_engine(settings.runtime_url, echo=settings.sql_echo)
    application.state.engine = engine
    application.state.session_factory = create_session_factory(engine)
    try:
        yield
    finally:
        engine.dispose()


app = FastAPI(
    title="BillBridge",
    description="AI-powered invoice processing, GST validation, and accounting workflow API.",
    lifespan=lifespan,
)

app.include_router(auth_router)
app.include_router(clients_router)
app.include_router(documents_router)
app.include_router(documents_read_router)
app.include_router(invoices_router)
app.include_router(organizations_router)


@app.get("/health")
def health_check() -> dict[str, str]:
    """Return service liveness status."""
    return {"status": "ok"}

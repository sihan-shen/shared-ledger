"""Minimal API entry point; domain routes will be added with their implementations."""

from fastapi import FastAPI

app = FastAPI(
    title="多人共享记账系统 API",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)


@app.get("/api/health")
def health() -> dict[str, str]:
    """Report process availability only; this does not connect to a database."""
    return {"status": "ok"}

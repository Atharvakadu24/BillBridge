from fastapi import FastAPI

app = FastAPI(
    title="BillBridge",
    description="AI-powered invoice processing, GST validation, and accounting workflow API.",
)


@app.get("/health")
def health_check() -> dict[str, str]:
    """Return service liveness status."""
    return {"status": "ok"}

"""FastAPI application entry point.

The model is loaded exactly once during application start-up (lifespan) and
reused for every request. The service exposes:

* ``GET  /health``  - liveness/readiness probe.
* ``POST /check``   - classify a prompt.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .classifier import PromptGuardClassifier
from .config import get_settings
from .schemas import CheckRequest, CheckResponse, HealthResponse

logging.basicConfig(
    level=get_settings().log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("llama-prompt-guard-api")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Load the model on start-up and expose it on ``app.state``."""
    settings = get_settings()
    classifier = PromptGuardClassifier(settings)
    # Offload the blocking load so the event loop stays responsive.
    import anyio

    await anyio.to_thread.run_sync(classifier.load)
    app.state.classifier = classifier
    logger.info("Application start-up complete (version %s)", __version__)
    try:
        yield
    finally:
        app.state.classifier = None
        logger.info("Application shut down")


app = FastAPI(
    title="llama-prompt-guard-api",
    description=(
        "Self-hosted classification service for Meta's Llama Prompt Guard 2 "
        "(86M) prompt-injection / jailbreak detection model."
    ),
    version=__version__,
    lifespan=lifespan,
)


@app.get("/health", response_model=HealthResponse, tags=["meta"])
async def health(request: Request) -> HealthResponse:
    """Report service and model readiness."""
    classifier: PromptGuardClassifier = request.app.state.classifier
    return HealthResponse(
        status="ok",
        model_id=classifier.model_id,
        device=classifier.device,
    )


@app.post("/check", response_model=CheckResponse, tags=["classification"])
async def check(payload: CheckRequest, request: Request) -> CheckResponse:
    """Classify a single prompt as BENIGN or MALICIOUS."""
    classifier: PromptGuardClassifier = request.app.state.classifier
    # Run the blocking inference off the event loop so health checks and
    # other requests stay responsive (critical on a single-core host).
    result = await run_in_threadpool(classifier.classify, payload.text)
    return CheckResponse(
        label=result.label,  # type: ignore[arg-type]
        malicious=result.malicious,
        confidence=result.confidence,
        probabilities=result.probabilities,
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Return a consistent JSON error envelope for request validation errors."""
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": 422,
                "detail": "Request validation failed.",
                "errors": jsonable_encoder(exc.errors()),
            }
        },
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """Return a consistent JSON error envelope for HTTP errors."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.status_code, "detail": exc.detail}},
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    """Catch-all handler so unexpected failures never leak a stack trace."""
    logger.exception("Unhandled error while processing %s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "error": {"code": 500, "detail": "Internal server error."}
        },
    )
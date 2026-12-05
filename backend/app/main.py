"""
FastAPI application factory.

Exposes REST API per OPS_COPILOT_API_SPEC.md.
"""
from __future__ import annotations

import logging
import importlib.util
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

from app.api.router import api_router
from app.api.auth import router as auth_router
from app.api.events import router as events_router
from app.api.rider_dashboard import router as rider_dashboard_router
from app.core.config import get_settings
from app.db.session import check_db_connection
from app.schemas.common import APIError
from app.services.assignment import AssignmentError
from app.services.capacity import CapacityExceededError
from app.services.state_machine import InvalidTransitionError
from app.services.authentication import require_dispatcher

logger = logging.getLogger(__name__)
settings = get_settings()

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    description="Operational Copilot for Disrupted Deliveries REST API",
)

# ── CORS ──────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def reject_untrusted_browser_origins(request: Request, call_next):
    """Block cross-site form submissions to cookie-authenticated mutations."""
    origin = request.headers.get("origin")
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and origin:
        allowed_origins = {value.rstrip("/") for value in settings.CORS_ORIGINS}
        if origin.rstrip("/") not in allowed_origins:
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"error": {
                    "code": "ORIGIN_NOT_ALLOWED",
                    "message": "This request origin is not allowed.",
                    "details": {},
                }},
            )
    return await call_next(request)


# ── Exception Handlers (Standard Error Format) ────────────────────────────────

@app.exception_handler(APIError)
def handle_api_error(request: Request, exc: APIError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }
        },
    )


@app.exception_handler(InvalidTransitionError)
def handle_invalid_transition(request: Request, exc: InvalidTransitionError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "error": {
                "code": "INVALID_STATE",
                "message": str(exc),
                "details": {
                    "current": exc.current.value,
                    "requested": exc.requested.value,
                },
            }
        },
    )


@app.exception_handler(CapacityExceededError)
def handle_capacity_exceeded(request: Request, exc: CapacityExceededError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "error": {
                "code": "CAPACITY_EXCEEDED",
                "message": str(exc),
                "details": {
                    "rider_id": exc.rider_id,
                    "rider_name": exc.rider_name,
                    "capacity_g": exc.capacity_g,
                    "current_load_g": exc.current_load_g,
                    "order_weight_g": exc.order_weight_g,
                },
            }
        },
    )


@app.exception_handler(AssignmentError)
def handle_assignment_error(request: Request, exc: AssignmentError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "error": {
                "code": "INVALID_STATE",
                "message": str(exc),
                "details": {},
            }
        },
    )


@app.exception_handler(RequestValidationError)
def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Pydantic includes raw ValueError instances in the optional ``ctx`` field
    # for model-validator errors. Keep useful validation details while making
    # the standard JSON error response serializable.
    errors = [
        {key: value for key, value in error.items() if key != "ctx"}
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Request validation failed.",
            "details": {"errors": jsonable_encoder(errors)},
            }
        },
    )


@app.exception_handler(HTTPException)
def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
    code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": code,
                "message": str(exc.detail),
                "details": {},
            }
        },
    )


@app.exception_handler(Exception)
def handle_generic_exception(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled server exception: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": {
                "code": "TRANSACTION_FAILED",
                "message": "An unexpected internal server error occurred.",
                "details": {},
            }
        },
    )


# ── Health ────────────────────────────────────────────────────────────────────
@app.get("/health", tags=["Health"])
@app.get("/api/v1/health", tags=["Health"], include_in_schema=False)
def health_check() -> dict:
    """
    Returns service health.
    HTTP 200 even when individual dependencies are degraded.
    Individual dependency failures are surfaced in the response body.
    """
    db_status = check_db_connection()
    if settings.OCR_PROVIDER == "mock":
        ocr_status = "ready_mock"
    elif importlib.util.find_spec("torch") and importlib.util.find_spec("transformers"):
        ocr_status = "ready_trocr_lazy"
    else:
        ocr_status = "degraded_missing_trocr_dependencies"

    if settings.LLM_PROVIDER == "mock":
        llm_status = "ready_mock"
    elif settings.GEMINI_API_KEY:
        llm_status = "ready_gemini"
    else:
        llm_status = "degraded_missing_api_key"
    return {
        "status": "ok",
        "database": db_status,
        "ocr": ocr_status,
        "llm": llm_status,
        "demo_mode": settings.DEMO_MODE,
    }


# ── Mount Routers (Both with /api/v1 prefix and bare routes for compatibility) ─
app.include_router(auth_router, prefix="/api/v1")
app.include_router(auth_router, include_in_schema=False)
app.include_router(rider_dashboard_router, prefix="/api/v1")
app.include_router(rider_dashboard_router, include_in_schema=False)
app.include_router(events_router, prefix="/api/v1")
app.include_router(events_router, include_in_schema=False)
app.include_router(api_router, prefix="/api/v1", dependencies=[Depends(require_dispatcher)])
app.include_router(api_router, include_in_schema=False, dependencies=[Depends(require_dispatcher)])


# ── Documentation compatibility aliases ───────────────────────────────────────
@app.get("/api/docs", include_in_schema=False)
def api_docs_redirect():
    return RedirectResponse(url="/docs")


@app.get("/api/openapi.json", include_in_schema=False)
def api_openapi_redirect():
    return RedirectResponse(url="/openapi.json")


# ── Root redirect ─────────────────────────────────────────────────────────────
@app.get("/", include_in_schema=False)
def root():
    return {"message": f"{settings.APP_NAME} API is running. See /docs"}

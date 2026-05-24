"""
authYantra middleware stack.

Exports (in registration order — last added = outermost):
  TenantIsolationMiddleware  — placeholder for future per-tenant enforcement
  ErrorHandlerMiddleware     — unhandled-exception → clean JSON 500
  RequestIDMiddleware        — injects X-Request-ID header + populates ctx var
  StructuredJSONFormatter    — JSON log formatter (wired up in main.py lifespan)
  request_id_ctx             — ContextVar readable from anywhere in the call stack
"""
import contextvars
import json
import logging
import time
import traceback
import uuid
from typing import Optional

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

# ---------------------------------------------------------------------------
# Context variable — set per-request, readable from any logger in the call chain
# ---------------------------------------------------------------------------
request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default=""
)
org_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("org_id", default="")
user_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("user_id", default="")


# ---------------------------------------------------------------------------
# JSON log formatter
# ---------------------------------------------------------------------------

class StructuredJSONFormatter(logging.Formatter):
    """
    Emit each log record as a single JSON line with standard fields.

    Fields always present:
      timestamp, level, logger, message
    Fields populated from context vars when set:
      request_id, org_id, user_id
    Additional fields merged from record.extra dict if present.
    """

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        rid = request_id_ctx.get("")
        if rid:
            entry["request_id"] = rid

        oid = org_id_ctx.get("")
        if oid:
            entry["org_id"] = oid

        uid = user_id_ctx.get("")
        if uid:
            entry["user_id"] = uid

        # Caller can attach extra={...} to any log call
        extra = getattr(record, "extra", None)
        if isinstance(extra, dict):
            entry.update(extra)

        if record.exc_info:
            entry["exc_info"] = self.formatException(record.exc_info)

        return json.dumps(entry, default=str)


def configure_json_logging(debug: bool = False) -> None:
    """
    Switch the root logger to emit JSON.  Call once at application startup.
    Preserves existing handlers — replaces their formatter.
    """
    formatter = StructuredJSONFormatter()
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        root.addHandler(handler)
    for handler in root.handlers:
        handler.setFormatter(formatter)
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    # Quiet noisy libraries
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.DEBUG if debug else logging.WARNING
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Request ID middleware
# ---------------------------------------------------------------------------

class RequestIDMiddleware(BaseHTTPMiddleware):
    """
    Generate a unique request ID for every request.

    * Reads X-Request-ID from incoming headers (allows upstream to propagate a trace ID).
    * Falls back to a new UUID4.
    * Stores the ID in request.state.request_id and in the request_id_ctx ContextVar
      so it appears in every log line emitted during this request.
    * Adds X-Request-ID to the response.
    * Logs method, path, status code, and latency at INFO level.
    """

    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = rid

        token = request_id_ctx.set(rid)
        start = time.perf_counter()
        logger = logging.getLogger("authyantra.access")

        try:
            response = await call_next(request)
        except Exception:
            request_id_ctx.reset(token)
            raise

        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        status = response.status_code

        logger.info(
            "%s %s %s",
            request.method,
            request.url.path,
            status,
            extra={
                "extra": {
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status,
                    "latency_ms": latency_ms,
                }
            },
        )

        response.headers["X-Request-ID"] = rid
        request_id_ctx.reset(token)
        return response


# ---------------------------------------------------------------------------
# Tenant isolation (placeholder)
# ---------------------------------------------------------------------------

class TenantIsolationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        return response


# ---------------------------------------------------------------------------
# Error handler
# ---------------------------------------------------------------------------

logger = logging.getLogger("authyantra.middleware")


class ErrorHandlerMiddleware(BaseHTTPMiddleware):
    """
    Catch unhandled exceptions, log the full traceback, return a clean JSON 500.
    In DEBUG mode the actual error message is included in the response.
    """

    async def dispatch(self, request: Request, call_next):
        try:
            response = await call_next(request)
            return response
        except HTTPException:
            raise
        except Exception as exc:
            logger.error(
                "Unhandled exception on %s %s\n%s",
                request.method,
                request.url.path,
                traceback.format_exc(),
            )
            try:
                from config import get_settings
                debug = get_settings().DEBUG
            except Exception:
                debug = False

            detail = str(exc) if debug else "Internal server error"
            return JSONResponse(
                status_code=500,
                content={"detail": detail, "error_code": "INTERNAL_ERROR"},
            )

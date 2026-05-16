import logging
import traceback

from fastapi import Request, HTTPException
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger("authyantra.middleware")


class TenantIsolationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        return response


class ErrorHandlerMiddleware(BaseHTTPMiddleware):
    """
    Catch unhandled exceptions, log the full traceback, and return a clean JSON 500.
    In DEBUG mode the actual error message is included in the response.
    """

    async def dispatch(self, request: Request, call_next):
        try:
            response = await call_next(request)
            return response
        except HTTPException:
            raise
        except Exception as exc:
            # Always log the full traceback so it appears in the server console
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

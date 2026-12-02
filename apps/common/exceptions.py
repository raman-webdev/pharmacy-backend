import logging

from django.db import IntegrityError
from django.db.models import ProtectedError
from rest_framework import status
from rest_framework.exceptions import APIException, ErrorDetail
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)

FALLBACK_CODES = {
    400: "validation_error",
    403: "permission_denied",
    404: "not_found",
    409: "conflict",
}


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state of the resource."
    default_code = "conflict"


def api_exception_handler(exc, context):
    # Safety nets: database-level conflicts become 409 instead of 500.
    if isinstance(exc, ProtectedError):
        exc = Conflict("This record is referenced by other records and cannot be deleted.")
    elif isinstance(exc, IntegrityError):
        logger.warning("IntegrityError reached the API layer: %s", exc)
        exc = Conflict("The request conflicts with existing data.")

    response = drf_exception_handler(exc, context)
    if response is None:  # genuine server error, let Django handle it
        return None

    data = response.data
    errors = None
    if isinstance(data, dict) and set(data) == {"detail"}:
        message = str(data["detail"])
    elif isinstance(data, dict):
        message, errors = "Invalid input.", data
    elif isinstance(data, list):
        message = " ".join(str(m) for m in data)
    else:
        message = str(data)

    detail = getattr(exc, "detail", None)
    if isinstance(detail, ErrorDetail):
        code = detail.code
    else:
        code = FALLBACK_CODES.get(response.status_code, "error")
    if response.status_code == status.HTTP_400_BAD_REQUEST and code == "invalid":
        code = "validation_error"

    body = {"status_code": response.status_code, "code": code, "detail": message}
    if errors:
        body["errors"] = errors
    response.data = body
    return response
from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme


class BranchAwareJWTScheme(SimpleJWTScheme):
    """Register our JWT authentication subclass for the Swagger Authorize button."""

    target_class = "apps.accounts.authentication.BranchAwareJWTAuthentication"


def add_error_responses(result, generator, request, public):
    schemas = result.setdefault("components", {}).setdefault("schemas", {})
    schemas.setdefault(
        "ApiError",
        {
            "type": "object",
            "properties": {
                "status_code": {"type": "integer"},
                "code": {"type": "string"},
                "detail": {"type": "string"},
                "errors": {},
            },
            "required": ["status_code", "code", "detail"],
        },
    )
    ref = {"$ref": "#/components/schemas/ApiError"}

    def resp(text):
        return {"description": text, "content": {"application/json": {"schema": ref}}}

    for path, item in result.get("paths", {}).items():
        is_auth_path = path.startswith(("/api/auth/login", "/api/auth/refresh"))
        for method, op in item.items():
            if method not in {"get", "post", "put", "patch", "delete"}:
                continue
            responses = op.setdefault("responses", {})
            if method in {"post", "put", "patch"}:
                responses.setdefault("400", resp("Validation error"))
            responses.setdefault("401", resp("Missing, invalid or expired credentials"))
            if not is_auth_path:
                responses.setdefault("403", resp("Not allowed for your role or branch"))
            if "{" in path:
                responses.setdefault("404", resp("Not found (or outside your branch)"))
    return result

from django.http import JsonResponse


def not_found(request, exception=None):
    return JsonResponse(
        {"status_code": 404, "code": "not_found", "detail": "Endpoint not found."},
        status=404,
    )


def server_error(request):
    return JsonResponse(
        {"status_code": 500, "code": "server_error", "detail": "Internal server error."},
        status=500,
    )
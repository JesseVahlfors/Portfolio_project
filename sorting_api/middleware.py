from corsheaders.middleware import CorsMiddleware
from django.conf import settings
from django.http import HttpResponse
from django.utils.cache import patch_vary_headers

from . import SORT_URL_PATH


class SortingCorsMiddleware(CorsMiddleware):
    """Keep the sorting route outside Portfolio's general CORS policy."""

    def check_preflight(self, request):
        if request.path_info != f"/{SORT_URL_PATH}":
            return super().check_preflight(request)
        if request.method == "OPTIONS" and "access-control-request-method" in request.headers:
            return HttpResponse(headers={"Content-Length": "0"})
        return None

    def add_response_headers(self, request, response):
        if request.path_info != f"/{SORT_URL_PATH}":
            return super().add_response_headers(request, response)

        patch_vary_headers(response, ("Origin",))
        origin = request.headers.get("origin")
        if origin and origin in settings.SORTING_CORS_ALLOWED_ORIGINS:
            response["Access-Control-Allow-Origin"] = origin
            if request.method == "OPTIONS" and "access-control-request-method" in request.headers:
                response["Access-Control-Allow-Methods"] = "POST"
                response["Access-Control-Allow-Headers"] = "content-type"
        return response

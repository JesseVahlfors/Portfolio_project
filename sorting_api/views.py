import json

from django.http import JsonResponse
from django.http.request import UnreadablePostError
from django.views.decorators.csrf import csrf_exempt

from .algorithms.bubble_sort import bubble_sort
from .algorithms.insertion_sort import insertion_sort
from .algorithms.merge_sort import merge_sort
from .algorithms.quick_sort import quick_sort
from .algorithms.selection_sort import selection_sort

MAX_REQUEST_BYTES = 1024
MAX_TRACE_STEPS = 2048
MAX_RESPONSE_BYTES = 128 * 1024
MAX_ARRAY_ITEMS = 34

SORTING_ALGORITHMS = {
    "bubble": bubble_sort,
    "selection": selection_sort,
    "insertion": insertion_sort,
    "merge": merge_sort,
    "quick": quick_sort,
}
TRACE_COUNTERS = {
    "compare": "comparisons",
    "write": "writes",
    "swap": "swaps",
    "move": "moves",
}


class TraceLimitExceeded(Exception):
    pass


def json_error(code, message, status, **kwargs):
    return JsonResponse({"error": message, "code": code}, status=status, **kwargs)


def reject_non_json_constant(value):
    raise ValueError(f"{value} is outside the JSON grammar")


@csrf_exempt
def sort(request):
    if request.method != "POST":
        return json_error("method_not_allowed", "Use POST.", 405, headers={"Allow": "POST"})

    # Read at most one byte past the limit before parsing the body.
    try:
        body = request.read(MAX_REQUEST_BYTES + 1)
    except UnreadablePostError:
        return json_error("invalid_json", "Expected a readable UTF-8 JSON body.", 400)
    if len(body) > MAX_REQUEST_BYTES:
        return json_error("request_too_large", "Request body exceeds 1,024 bytes.", 413)
    if request.content_type != "application/json":
        return json_error("unsupported_media_type", "Use application/json.", 415)

    try:
        payload = json.loads(body.decode("utf-8"), parse_constant=reject_non_json_constant)
    except (ValueError, RecursionError):
        return json_error("invalid_json", "Expected a valid UTF-8 JSON body.", 400)
    if not isinstance(payload, dict):
        return json_error("invalid_object", "Expected a JSON object.", 400)

    values = payload.get("array")
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= MAX_ARRAY_ITEMS
        or not all(type(value) is int and 1 <= value <= 10 for value in values)
    ):
        return json_error("invalid_array", "'array' must contain 1–34 integers from 1–10.", 400)
    algorithm = payload.get("algorithm")
    if not isinstance(algorithm, str) or algorithm not in SORTING_ALGORITHMS:
        return json_error(
            "invalid_algorithm",
            f"'algorithm' must be one of: {', '.join(SORTING_ALGORITHMS)}.",
            400,
        )

    steps = []
    stats = dict.fromkeys(TRACE_COUNTERS.values(), 0)

    def record_step(step):
        if len(steps) >= MAX_TRACE_STEPS:
            raise TraceLimitExceeded
        steps.append(step)
        counter = TRACE_COUNTERS.get(step["type"])
        if counter is not None:
            stats[counter] += 1

    try:
        sorted_array = SORTING_ALGORITHMS[algorithm](values, record_step)
    except TraceLimitExceeded:
        return json_error("trace_too_large", "Trace exceeds the step limit.", 500)

    response = JsonResponse(
        {"sorted": sorted_array, "steps": steps, "stats": stats},
        json_dumps_params={"separators": (",", ":")},
    )
    if len(response.content) > MAX_RESPONSE_BYTES:
        return json_error("response_too_large", "Response exceeds the byte limit.", 500)
    return response

import json
from collections import Counter

import pytest
from django.test import Client
from django.http import HttpRequest
from django.http.request import UnreadablePostError
from django.urls import reverse

from sorting_api import views

URL = "/api/sorting/sort/"
VALID_BODY = b'{"array":[3,1,2],"algorithm":"bubble"}'


def test_anonymous_post_returns_legacy_bubble_trace():
    response = Client(enforce_csrf_checks=True).post(
        URL, VALID_BODY, content_type="application/json"
    )

    assert response.status_code == 200
    assert response.json() == {
        "sorted": [1, 2, 3],
        "steps": [
            {"type": "compare", "indices": [0, 1]},
            {"type": "swap", "indices": [0, 1]},
            {"type": "compare", "indices": [1, 2]},
            {"type": "swap", "indices": [1, 2]},
            {"type": "sorted", "indices": [2]},
            {"type": "compare", "indices": [0, 1]},
            {"type": "sorted", "indices": [1]},
            {"type": "sorted", "indices": [0]},
        ],
        "stats": {"comparisons": 3, "writes": 0, "swaps": 2, "moves": 0},
    }


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b"", "invalid_json"),
        (b'{"array":[1]', "invalid_json"),
        (b'{"array":[1],"algorithm":"bubble","extra":"\xff"}', "invalid_json"),
        (b'{"array":[NaN],"algorithm":"bubble"}', "invalid_json"),
        (b'{"array":[Infinity],"algorithm":"bubble"}', "invalid_json"),
        (b'{"array":[-Infinity],"algorithm":"bubble"}', "invalid_json"),
        (b"[]", "invalid_object"),
        (b"null", "invalid_object"),
        (b'{"algorithm":"bubble"}', "invalid_array"),
        (b'{"array":1,"algorithm":"bubble"}', "invalid_array"),
        (b'{"array":[],"algorithm":"bubble"}', "invalid_array"),
        (b'{"array":[' + b"1," * 34 + b'1],"algorithm":"bubble"}', "invalid_array"),
        (b'{"array":[true],"algorithm":"bubble"}', "invalid_array"),
        (b'{"array":[1.0],"algorithm":"bubble"}', "invalid_array"),
        (b'{"array":[1e0],"algorithm":"bubble"}', "invalid_array"),
        (b'{"array":["1"],"algorithm":"bubble"}', "invalid_array"),
        (b'{"array":[0],"algorithm":"bubble"}', "invalid_array"),
        (b'{"array":[11],"algorithm":"bubble"}', "invalid_array"),
        (b'{"array":[1]}', "invalid_algorithm"),
        (b'{"array":[1],"algorithm":[]}', "invalid_algorithm"),
        (b'{"array":[1],"algorithm":"Bubble"}', "invalid_algorithm"),
    ],
)
def test_invalid_requests_return_json_error(body, code):
    response = Client(raise_request_exception=False).post(
        URL, body, content_type="application/json", CONTENT_TYPE="application/json"
    )
    assert_error(response, 400, code)


def assert_error(response, status, code):
    assert response.status_code == status
    data = response.json()
    assert set(data) == {"code", "error"}
    assert data["code"] == code
    assert isinstance(data["error"], str) and data["error"]


def test_request_body_limit_counts_whitespace_and_accepts_exact_limit():
    client = Client()
    response = client.post(URL, VALID_BODY.ljust(1024), content_type="application/json")
    assert response.status_code == 200
    assert response.json()["sorted"] == [1, 2, 3]
    response = client.post(URL, b"{" * 1025, content_type="application/json")
    assert_error(response, 413, "request_too_large")


def test_unreadable_body_returns_json_error(monkeypatch):
    def broken_read(self, size):
        assert size == 1025
        raise UnreadablePostError("Connection interrupted")

    monkeypatch.setattr(HttpRequest, "read", broken_read)
    response = Client().post(URL, VALID_BODY, content_type="application/json")
    assert_error(response, 400, "invalid_json")


def test_only_post_and_json_are_supported():
    client = Client(raise_request_exception=False)
    response = client.get(URL)
    assert_error(response, 405, "method_not_allowed")
    assert response["Allow"] == "POST"
    response = client.post(URL, VALID_BODY, content_type="text/plain")
    assert_error(response, 415, "unsupported_media_type")


def test_trace_budget_allows_exact_limit_and_rejects_next_step(monkeypatch):
    client = Client()
    monkeypatch.setattr(views, "MAX_TRACE_STEPS", 8)
    response = client.post(URL, VALID_BODY, content_type="application/json")
    assert response.status_code == 200
    assert len(response.json()["steps"]) == 8
    monkeypatch.setattr(views, "MAX_TRACE_STEPS", 7)
    response = client.post(URL, VALID_BODY, content_type="application/json")
    assert_error(response, 500, "trace_too_large")


def test_response_budget_measures_compact_json_bytes(monkeypatch):
    client = Client()
    response = client.post(URL, VALID_BODY, content_type="application/json")
    compact_body = json.dumps(response.json(), separators=(",", ":")).encode()
    monkeypatch.setattr(views, "MAX_RESPONSE_BYTES", len(compact_body))
    response = client.post(URL, VALID_BODY, content_type="application/json")
    assert response.content == compact_body
    monkeypatch.setattr(views, "MAX_RESPONSE_BYTES", len(compact_body) - 1)
    response = client.post(URL, VALID_BODY, content_type="application/json")
    assert_error(response, 500, "response_too_large")


def test_sorting_cors_isolated_from_portfolio_cors(settings):
    react_origins = ["https://sort.example.test", "http://localhost:5173"]
    portfolio_origin = "https://portfolio.example.test"
    settings.SORTING_CORS_ALLOWED_ORIGINS = react_origins
    settings.CORS_ALLOWED_ORIGINS = [portfolio_origin]
    settings.CORS_ALLOW_CREDENTIALS = True
    client = Client()
    preflight = {
        "access-control-request-method": "POST",
        "access-control-request-headers": "content-type",
    }

    def assert_sorting_cors(response, allowed_origin):
        assert response.headers.get("Access-Control-Allow-Origin") == allowed_origin
        assert "Access-Control-Allow-Credentials" not in response.headers
        assert "origin" in response["Vary"].lower()

    for origin in [*react_origins, portfolio_origin, "https://other.example.test"]:
        allowed_origin = origin if origin in react_origins else None
        headers = {"origin": origin}
        response = client.options(URL, headers={**headers, **preflight})
        assert response.status_code == 200
        assert_sorting_cors(response, allowed_origin)
        if allowed_origin:
            assert response["Access-Control-Allow-Methods"] == "POST"
            assert response["Access-Control-Allow-Headers"] == "content-type"
        else:
            assert "Access-Control-Allow-Methods" not in response.headers
        response = client.post(
            URL, VALID_BODY, content_type="application/json", headers=headers
        )
        assert response.status_code == 200
        assert_sorting_cors(response, allowed_origin)

    response = client.post(
        URL, b"{", content_type="application/json", headers={"origin": react_origins[0]}
    )
    assert_error(response, 400, "invalid_json")
    assert_sorting_cors(response, react_origins[0])

    admin_login = reverse("admin:login")
    response = client.get(admin_login, headers={"origin": portfolio_origin})
    assert response.status_code == 200
    assert response["Access-Control-Allow-Origin"] == portfolio_origin
    assert response["Access-Control-Allow-Credentials"] == "true"
    response = client.get(admin_login, headers={"origin": react_origins[0]})
    assert "Access-Control-Allow-Origin" not in response.headers


MAX_ARRAY = sorted([*range(1, 11)] * 3 + [1, 4, 7, 10])


@pytest.mark.parametrize("algorithm", ["bubble", "selection", "insertion", "merge", "quick"])
@pytest.mark.parametrize(
    "values",
    [[1], [10], [3, 8, 4, 2, 8, 3, 1], MAX_ARRAY, MAX_ARRAY[::-1], [10] * 34, [10, 1] * 17],
    ids=["min-item", "max-item", "mixed", "ascending", "descending", "equal", "alternating"],
)
def test_supported_arrays_have_complete_replay_and_fit_budgets(algorithm, values):
    body = json.dumps({"algorithm": algorithm, "array": values}, separators=(",", ":"))
    assert len(body.encode()) <= 1024
    response = Client().post(URL, body, content_type="application/json")
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {"sorted", "steps", "stats"}
    assert data["sorted"] == sorted(values)
    assert len(data["steps"]) <= 2048
    assert len(response.content) <= 128 * 1024
    assert response.content == json.dumps(data, separators=(",", ":")).encode()
    assert_replay(values, data)


def assert_replay(values, data):
    schemas = {
        "compare": {"indices"},
        "swap": {"indices"},
        "write": {"index", "value"},
        "hold": {"value"},
        "release": set(),
        "gap": {"index"},
        "ungap": set(),
        "move": {"from", "to"},
        "group": {"start", "length", "depth"},
        "pivot": {"index"},
        "unpivot": set(),
        "sorted": {"indices"},
    }
    replay = values.copy()
    counts = Counter()
    finalized = set()
    depths = [0] * len(values)
    held = gap = pivot = None

    for step in data["steps"]:
        kind = step["type"]
        counts[kind] += 1
        assert set(step) == {"type"} | schemas[kind]
        for field in schemas[kind] & {"index", "from", "to", "start"}:
            assert type(step[field]) is int and 0 <= step[field] < len(values)
        if "indices" in step:
            assert isinstance(step["indices"], list) and step["indices"]
            assert all(type(index) is int and 0 <= index < len(values) for index in step["indices"])
        if "value" in step:
            assert type(step["value"]) is int and 1 <= step["value"] <= 10

        match kind:
            case "compare":
                assert len(step["indices"]) == (1 if held is not None else 2)
            case "swap":
                left, right = step["indices"]
                assert left != right
                assert not finalized.intersection((left, right))
                replay[left], replay[right] = replay[right], replay[left]
            case "write":
                assert step["index"] not in finalized
                replay[step["index"]] = step["value"]
            case "move":
                assert step["from"] != step["to"]
                start, end = sorted((step["from"], step["to"]))
                assert not finalized.intersection(range(start, end + 1))
                replay.insert(step["to"], replay.pop(step["from"]))
            case "hold":
                assert held is None
                held = step["value"]
            case "release":
                assert held is not None
                held = None
            case "gap":
                assert held is not None
                gap = step["index"]
            case "ungap":
                assert gap is not None
                gap = None
            case "group":
                start, length, depth = step["start"], step["length"], step["depth"]
                assert type(length) is int and 2 <= length <= len(values) - start
                assert type(depth) is int and 0 <= depth < len(values)
                depths[start:start + length] = [depth] * length
            case "pivot":
                pivot = step["index"]
            case "unpivot":
                assert pivot is not None
                pivot = None
            case "sorted":
                indices = step["indices"]
                assert len(indices) == len(set(indices))
                assert not finalized.intersection(indices)
                assert all(replay[index] == data["sorted"][index] for index in indices)
                finalized.update(indices)

    assert replay == data["sorted"]
    assert finalized == set(range(len(values)))
    assert held is None and gap is None and pivot is None and not any(depths)
    assert data["stats"] == {
        "comparisons": counts["compare"],
        "writes": counts["write"],
        "swaps": counts["swap"],
        "moves": counts["move"],
    }

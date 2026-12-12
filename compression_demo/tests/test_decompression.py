import base64

import pytest
from compression_tool.compressor import compress
from compression_tool.decompressor import decompress
from django.urls import reverse

from compression_demo.decoder import OutputLimitExceeded, decompress_bounded
from compression_demo.views import MAX_DECOMPRESSED_BYTES, MAX_ENCODED_BYTES

pytestmark = pytest.mark.django_db

@pytest.fixture
def decompress_url():
    return reverse("decompress")

def test_decompress_rejects_get(client, decompress_url):
    response = client.get(decompress_url)

    assert response.status_code == 405

def test_decompress_missing_payload(client, decompress_url):
    response = client.post(decompress_url, {"compressed_b64": "not/base64!!!"})

    assert response.status_code == 200
    assert b"Invalid base64" in response.content

def test_decompress_invalid_base64(client, decompress_url):
    response = client.post(decompress_url, {"compressed_b64": "not-base64!!!"})

    assert response.status_code == 200
    assert b"Invalid base64" in response.content

def test_decompress_roundtrip(client, decompress_url):
    original = "hello world"
    compressed = compress(original.encode("utf-8"))
    payload = base64.b64encode(compressed).decode("ascii")

    response = client.post(decompress_url, {"compressed_b64": payload})

    assert response.status_code == 200
    assert b"hello world" in response.content


@pytest.mark.parametrize(
    "original",
    [b"", b"x" * 11, bytes(range(256)) * 3, "Toimiva ääkkönen 🐍".encode()],
    ids=["empty", "single-symbol-with-padding", "full-alphabet-with-ties", "unicode"],
)
def test_bounded_decoder_matches_pinned_library(original):
    payload = compress(original)

    assert decompress_bounded(payload, len(original)) == decompress(payload) == original


@pytest.mark.parametrize("original", [b"x" * 11, b"abac" * 4])
def test_bounded_decoder_enforces_output_budget(original):
    with pytest.raises(OutputLimitExceeded):
        decompress_bounded(compress(original), len(original) - 1)


@pytest.mark.parametrize(
    "payload",
    [
        b"bad header",
        b"HUF1|pad=0|freq=65:1|",
        b"HUF1|pad=1|freq=|",
        b"HUF1|pad=0|freq=|\x00",
        b"HUF1|pad=7|freq=65:1|\x01",
        b"HUF1|pad=7|freq=65:1|\x80",
        b"HUF1|pad=7|freq=65:2|\x00",
        b"HUF1|pad=7|freq=65:3,66:1,67:1|\x00",
        b"HUF1|pad=7|freq=65:1,65:1|\x00",
        b"HUF1|pad=7|freq=65:" + b"1" * 4096 + b"|\x00",
    ],
    ids=[
        "malformed-header",
        "missing-body",
        "empty-with-padding",
        "missing-frequency",
        "nonzero-padding",
        "invalid-single-symbol-code",
        "frequency-mismatch",
        "partial-code",
        "duplicate-frequency",
        "oversized-header",
    ],
)
def test_bounded_decoder_rejects_malformed_payload(payload):
    with pytest.raises(ValueError) as error:
        decompress_bounded(payload, MAX_DECOMPRESSED_BYTES)

    assert not isinstance(error.value, OutputLimitExceeded)


def test_decompress_encoded_input_boundary(client, decompress_url):
    at_limit = "A" * MAX_ENCODED_BYTES

    response = client.post(decompress_url, {"compressed_b64": at_limit})
    assert response.status_code == 200
    assert b"valid JV compressed payload" in response.content

    response = client.post(decompress_url, {"compressed_b64": at_limit + "A"})
    assert response.status_code == 200
    assert b"max 400 KiB" in response.content


@pytest.mark.parametrize("extra_bytes", [0, 1])
def test_decompress_high_expansion_boundary(client, decompress_url, extra_bytes):
    # A two-symbol stream uses one bit per byte, well within the encoded limit.
    original = b"ab" * (MAX_DECOMPRESSED_BYTES // 2) + b"a" * extra_bytes
    payload = base64.b64encode(compress(original))
    assert len(payload) < MAX_ENCODED_BYTES

    response = client.post(decompress_url, {"compressed_b64": payload.decode("ascii")})

    assert response.status_code == 200
    if extra_bytes:
        assert b"max 1 MiB" in response.content
        assert original[:128] not in response.content
    else:
        assert original in response.content


def test_decompress_error_does_not_expose_header(client, decompress_url):
    payload = base64.b64encode(b"private-header|pad=0|freq=65:1|\x00").decode("ascii")

    response = client.post(decompress_url, {"compressed_b64": payload})

    assert response.status_code == 200
    assert b"valid JV compressed payload" in response.content
    assert b"private-header" not in response.content

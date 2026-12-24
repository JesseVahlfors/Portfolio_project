import pytest
import base64
from django.urls import reverse

from compression_demo.views import MAX_TEXTAREA_BYTES

pytestmark = pytest.mark.django_db

def test_demo__page_loads(client):
    url = reverse("compression_demo")
    response = client.get(url)

    assert response.status_code == 200
    assert b'JV Compression Tool' in response.content

def _extract_textarea_value(html: str, textarea_id: str):
    """ 
    Extract inner text of a <textarea id="...">
    """
    marker = f'id="{textarea_id}"'
    i = html.find(marker)
    assert i != -1, f"Expected textarea with id={textarea_id}"

    tag_start = html.rfind("<textarea", 0, i)
    assert tag_start != -1, f"Expected <textarea ...> start tag"

    content_start = html.find(">", tag_start) + 1
    assert content_start != 0, f"Expected end of <textarea ...> openin tag"

    content_end = html.find("</textarea>", content_start)
    assert content_end != -1, f"Expected </textarea> closing tag"

    return html[content_start:content_end].strip()

@pytest.mark.parametrize(
    "original_text",
    [
        "Huffman coding is a data compression algorithm. It works best when the input contains "
        "repeated patterns. Huffman coding, Huffman coding, Huffman coding!",
        "éÅæøñüßä" * (MAX_TEXTAREA_BYTES // 16),
    ],
    ids=["ordinary-text", "maximum-utf8-input"],
)
def test_roundtrip_compress_then_decompress(client, original_text):
    compress_url = reverse("compress")
    decompress_url = reverse("decompress")

    # Compress (HTTP)
    compress_response = client.post(compress_url, {"input_text": original_text})
    assert compress_response.status_code == 200
    
    compress_html = compress_response.content.decode("utf-8")
    compressed_b64 = _extract_textarea_value(compress_html, "compressed-b64-output")
    assert compressed_b64

    # Decompress (HTTP)
    decompress_response = client.post(decompress_url, {"compressed_b64": compressed_b64})
    assert decompress_response.status_code == 200

    decompress_html = decompress_response.content.decode("utf-8")
    roundtrip_test = _extract_textarea_value(decompress_html, "decompressed-text-output")

    assert roundtrip_test == original_text
    assert "demo-error" not in compress_html
    assert "demo-error" not in decompress_html
    assert 'id="compression-status" hx-swap-oob="innerHTML"' in compress_html
    assert 'id="decompress-status" hx-swap-oob="innerHTML"' in decompress_html
    assert "Decompression complete." in decompress_html


@pytest.mark.parametrize(
    ("route", "data", "status_id", "message"),
    [
        ("compress", {"input_text": ""}, "compression-status", "Please enter some text"),
        ("decompress", {"compressed_b64": "!"}, "decompress-status", "Invalid base64 input."),
    ],
)
def test_error_partial_renders_error_in_status(client, route, data, status_id, message):
    response = client.post(reverse(route), data)

    assert response.status_code == 200
    html = response.content.decode()
    assert html.index("</textarea>") < html.index(f'id="{status_id}" hx-swap-oob="innerHTML"')
    assert (
        f'<p class="mt-4 demo-error rounded-md border p-3">{message}</p>'
        in html.split(f'id="{status_id}"', 1)[1]
    )

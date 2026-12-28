import pytest
import base64
from django.test.html import parse_html
from django.urls import reverse

from compression_demo.views import MAX_TEXTAREA_BYTES

pytestmark = pytest.mark.django_db

def test_demo__page_loads(client):
    url = reverse("compression_demo")
    response = client.get(url)

    assert response.status_code == 200
    assert b'JV Compression Tool' in response.content


def _elements_with_ancestors(element, ancestors=()):
    yield element, ancestors
    for child in element.children:
        if not isinstance(child, str):
            yield from _elements_with_ancestors(child, (*ancestors, element))


def _element_by_id(document, element_id):
    [(element, ancestors)] = [
        (element, ancestors)
        for element, ancestors in _elements_with_ancestors(document)
        if dict(element.attributes).get("id") == element_id
    ]
    return element, ancestors


def _assert_outside_live_regions(element, ancestors):
    for node in (*ancestors, element):
        attributes = dict(node.attributes)
        assert attributes.get("aria-live", "off") == "off", attributes
        assert not {"alert", "log", "marquee", "status", "timer"}.intersection(
            attributes.get("role", "").split()
        ), attributes


@pytest.mark.parametrize(
    ("route", "result_id", "status_id"),
    [
        ("compress", "compression-result", "compression-status"),
        ("decompress", "decompress-result", "decompress-status"),
    ],
)
def test_result_swap_target_is_outside_live_regions(client, route, result_id, status_id):
    response = client.get(reverse("compression_demo"))
    assert response.status_code == 200
    document = parse_html(response.content.decode())
    [form] = [
        element for element, _ in _elements_with_ancestors(document)
        if element.name == "form" and dict(element.attributes).get("hx-post") == reverse(route)
    ]
    assert dict(form.attributes)["hx-target"] == f"#{result_id}"
    result, ancestors = _element_by_id(document, result_id)
    _assert_outside_live_regions(result, ancestors)
    status, status_ancestors = _element_by_id(document, status_id)
    assert dict(status.attributes)["role"] == "status"
    assert all(ancestor is not result for ancestor in status_ancestors)


def _success_status(html, textarea_id, status_id):
    document = parse_html(html)
    status, _ = _element_by_id(document, status_id)
    assert dict(status.attributes).get("hx-swap-oob") == "innerHTML"
    textarea, ancestors = _element_by_id(document, textarea_id)
    assert textarea.name == "textarea"
    assert all(ancestor is not status for ancestor in ancestors)
    _assert_outside_live_regions(textarea, ancestors)
    [message] = status.children
    assert message.name == "p"
    [text] = message.children
    return text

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

    compress_response = client.post(compress_url, {"input_text": original_text}, HTTP_HX_REQUEST="true")
    assert compress_response.status_code == 200
    
    compress_html = compress_response.content.decode("utf-8")
    compressed_b64 = _extract_textarea_value(compress_html, "compressed-b64-output")
    assert compressed_b64

    decompress_response = client.post(decompress_url, {"compressed_b64": compressed_b64}, HTTP_HX_REQUEST="true")
    assert decompress_response.status_code == 200

    decompress_html = decompress_response.content.decode("utf-8")
    roundtrip_test = _extract_textarea_value(decompress_html, "decompressed-text-output")

    assert roundtrip_test == original_text
    assert "demo-error" not in compress_html
    assert "demo-error" not in decompress_html
    compress_status = _success_status(compress_html, "compressed-b64-output", "compression-status")
    assert compress_status.startswith(("Compressed to ", "Compressed output is larger than the original"))
    assert _success_status(
        decompress_html, "decompressed-text-output", "decompress-status"
    ) == "Decompression complete."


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

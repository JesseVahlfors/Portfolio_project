import base64
from binascii import Error as BinasciiError

from compression_tool.compressor import compress
from django.core.exceptions import RequestDataTooBig
from django.shortcuts import render
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from home.models import Profile

from .decoder import OutputLimitExceeded, decompress_bounded

MAX_TEXTAREA_BYTES = 250 * 1024 #250 kb
MAX_ENCODED_BYTES = 400 * 1024
MAX_DECOMPRESSED_BYTES = 1024 * 1024


class CompressionDemoView(TemplateView):
    template_name = 'compression_demo/compression_demo.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["profile"] = Profile.objects.first()
        return context

@require_POST
def compress_action(request):
    compress_url = 'compression_demo/_compress_results.html'  
    input_text = request.POST.get("input_text", "")

    original_size = 0
    compressed_size = 0
    compression_ratio = 0

    if not input_text.strip():
        return render(request, compress_url, {
            "compressed_b64": "",
            "original_size": 0,
            "compressed_size": None,
            "compression_ratio": None,
            "summary": "Please enter some text",
        })

    input_bytes = input_text.encode("utf-8")
    
    if len(input_bytes) > MAX_TEXTAREA_BYTES:
        return render(request, compress_url, {
            "compressed_b64": "",
            "original_size": len(input_bytes),
            "compressed_size": None,
            "compression_ratio": None,
            "summary": "Input is too long (max 250 KB).",
        })
    
    original_size = len(input_bytes)
    compressed = compress(input_bytes)
    compressed_size = len(compressed)
    
    base64_string = base64.b64encode(compressed).decode("ascii")
    
    compression_ratio = 0 if original_size == 0 else round((compressed_size / original_size) * 100, 1)
    if compression_ratio < 100:
        summary = f"Compressed to {compressed_size} bytes ({compression_ratio} % of original)."
    else:
        summary = "Compressed output is larger than the original (common for small inputs due to header overhead)."

    

    return render(request, compress_url, {
    "compressed_b64": base64_string,
    "original_size": original_size,
    "compressed_size": compressed_size,
    "compression_ratio": compression_ratio,
    "summary": summary
    })


@require_POST
def decompress_action(request):
    template = "compression_demo/_decompress_results.html"

    def show_error(message):
        return render(request, template, {"decompressed_text": "", "error": message})

    try:
        compressed_b64 = request.POST.get("compressed_b64", "")
    except RequestDataTooBig:
        return show_error("Compressed input is too long (max 400 KiB).")

    # Valid base64 is ASCII, so its character count is its byte count.
    if len(compressed_b64) > MAX_ENCODED_BYTES:
        return show_error("Compressed input is too long (max 400 KiB).")
    if not compressed_b64.strip():
        return show_error("Please paste compressed data.")

    try:
        compressed_bytes = base64.b64decode(compressed_b64, validate=True)
    except (BinasciiError, ValueError):
        return show_error("Invalid base64 input.")

    try:
        raw = decompress_bounded(compressed_bytes, MAX_DECOMPRESSED_BYTES)
    except OutputLimitExceeded:
        return show_error("Decompressed output is too large (max 1 MiB).")
    except ValueError:
        return show_error("That data doesn't look like a valid JV compressed payload.")

    return render(request, template, {"decompressed_text": raw.decode("utf-8", errors="replace")})

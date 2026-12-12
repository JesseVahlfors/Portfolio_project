"""Bounded decoder for the format emitted by jv-compression-tool 0.1.2."""

from collections import Counter

from compression_tool.build_tree import build_tree
from compression_tool.header import decode_header_and_payload

# A header for an in-budget payload has at most 256 byte symbols and
# seven decimal digits per count. The compressor's header fits within 4 KiB.
MAX_HEADER_BYTES = 4 * 1024


class OutputLimitExceeded(ValueError):
    """The decoded data would exceed the output budget."""


def decompress_bounded(data: bytes, max_output_bytes: int) -> bytes:
    # Bound header parsing before the library splits fields and parses integers.
    if data[:MAX_HEADER_BYTES].count(b"|") < 3:
        raise ValueError("Missing or oversized JV header")

    (_, pad_len, frequency), body = decode_header_and_payload(data)
    if not body:
        if frequency or pad_len:
            raise ValueError("Missing JV payload")
        return b""
    if not frequency or body[-1] & ((1 << pad_len) - 1):
        raise ValueError("Invalid JV payload or padding")

    root = build_tree(frequency)
    node = root
    output = bytearray()

    # JV assigns code 0 to a one-symbol tree. Multi-symbol trees use the
    # usual left (0) and right (1) branches. Bits are packed most significant first.
    last_index = len(body) - 1
    for index, byte in enumerate(body):
        last_shift = pad_len if index == last_index else 0
        for shift in range(7, last_shift - 1, -1):
            bit = (byte >> shift) & 1
            if root.is_leaf:
                if bit:
                    raise ValueError("Invalid JV code")
            else:
                node = node.right if bit else node.left

            if node.is_leaf:
                if len(output) >= max_output_bytes:
                    raise OutputLimitExceeded
                output.append(node.symbol)
                node = root

    if node is not root or Counter(output) != frequency:
        raise ValueError("JV payload does not match its header")

    return bytes(output)

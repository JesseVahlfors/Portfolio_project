"""Line-level helpers for the CI checks that read Markdown."""

import re

FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")


def unfenced_lines(markdown):
    fence = None
    for number, line in enumerate(markdown.splitlines(), start=1):
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
            continue
        if marker:
            fence = marker[1]
            continue
        yield number, line

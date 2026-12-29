"""Validate the static SVG vocabulary used for project diagrams."""

import re
from xml.parsers import expat

from django.core.exceptions import ValidationError

from .validators import MAX_IMAGE_DIMENSION

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
MAX_SVG_BYTES = 256 * 1024
MAX_ELEMENTS = 2000
MAX_DEPTH = 24
MAX_ATTRIBUTE_LENGTH = 4096

NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
LENGTH = re.compile(rf"({NUMBER})(px|%)?")
SEPARATOR = r"(?:[ \t\r\n]*,[ \t\r\n]*|[ \t\r\n]+)"
VIEW_BOX = re.compile(SEPARATOR.join([rf"({NUMBER})"] * 4))
ID = r"[A-Za-z_][A-Za-z0-9_.-]{0,127}"
LOCAL_URL = re.compile(rf"url\(#({ID})\)")
COLOR = re.compile(r"(?:#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})|[a-zA-Z]+)")
RGBA = re.compile(rf"rgba\(\s*([0-9]{{1,3}})\s*,\s*([0-9]{{1,3}})\s*,"
                  rf"\s*([0-9]{{1,3}})\s*,\s*({NUMBER})\s*\)")
FONT_FAMILY = re.compile(r"""[a-zA-Z0-9 _,"'-]+""")
PATH_DATA = re.compile(r"[MmZzLlHhVvCcSsQqTtAa0-9Ee+., \t\r\n-]+")

GRAPHICS = {"rect", "circle", "ellipse", "line", "path", "g", "text"}
DESCRIPTIONS = {"title", "desc"}
CHILDREN = {
    "svg": GRAPHICS | DESCRIPTIONS | {"defs"},
    "g": GRAPHICS | DESCRIPTIONS,
    "defs": {"marker", "filter"},
    "marker": {"rect", "circle", "ellipse", "line", "path"},
    "filter": {"feDropShadow"},
    "text": {"tspan"},
}
PRESENTATION = set(
    "fill stroke stroke-width stroke-linecap stroke-linejoin stroke-dasharray "
    "opacity fill-opacity stroke-opacity font-family font-size font-weight "
    "text-anchor dominant-baseline".split()
)
REFERENCES = {
    "marker-start": "marker",
    "marker-mid": "marker",
    "marker-end": "marker",
    "filter": "filter",
}
ATTRIBUTES = {
    "svg": "width height viewBox role aria-labelledby aria-describedby",
    "g": "",
    "path": "d",
    "rect": "x y rx ry width height",
    "circle": "cx cy r",
    "ellipse": "cx cy rx ry",
    "line": "x1 x2 y1 y2",
    "text": "x y dx dy",
    "tspan": "x y dx dy",
    "title": "",
    "desc": "",
    "defs": "",
    "marker": "viewBox refX refY markerWidth markerHeight orient",
    "filter": "x y width height",
    "feDropShadow": "dx dy stdDeviation flood-color flood-opacity",
}
CHOICES = {
    "role": {"img"},
    "orient": {"auto", "auto-start-reverse"},
    "stroke-linecap": {"butt", "round", "square"},
    "stroke-linejoin": {"miter", "round", "bevel"},
    "font-weight": {"normal", "bold", *(str(weight) for weight in range(100, 1000, 100))},
    "text-anchor": {"start", "middle", "end"},
    "dominant-baseline": {"auto", "middle", "central", "alphabetic", "hanging"},
}


def _reject(*_):
    raise ValidationError(
        "Upload a static SVG with valid dimensions and supported elements and attributes.",
        code="invalid_diagram_svg",
    )


def _length(value, *, units=("", "px"), minimum=-MAX_IMAGE_DIMENSION,
            maximum=MAX_IMAGE_DIMENSION):
    match = LENGTH.fullmatch(value)
    if not match or (match[2] or "") not in units:
        _reject()
    number = float(match[1])
    if not minimum <= number <= maximum:
        _reject()
    return number


def _view_box(value):
    match = VIEW_BOX.fullmatch(value)
    if not match:
        _reject()
    x, y, width, height = match.groups()
    _length(x)
    _length(y)
    return _length(width, minimum=0.01), _length(height, minimum=0.01)


def _geometry(attributes):
    # Explicit viewport sizes also need to be bounded when a viewBox is present.
    size = tuple(
        _length(attributes[name].strip(), minimum=0.01) if name in attributes else None
        for name in ("width", "height")
    )
    if "viewBox" in attributes:
        return _view_box(attributes["viewBox"].strip())
    if None in size:
        _reject()
    return size


def _validate_attribute(element, name, value):
    if name in CHOICES:
        if value not in CHOICES[name]:
            _reject()
    elif name in {"fill", "stroke", "flood-color"}:
        if not COLOR.fullmatch(value):
            color = RGBA.fullmatch(value)
            if not color or any(int(channel) > 255 for channel in color.groups()[:3]):
                _reject()
            _length(color[4], units=("",), minimum=0, maximum=1)
    elif name == "font-family":
        if not FONT_FAMILY.fullmatch(value):
            _reject()
    elif name in {"id", "aria-labelledby", "aria-describedby"}:
        tokens = [value] if name == "id" else value.split()
        if not tokens or any(not re.fullmatch(ID, token) for token in tokens):
            _reject()
    elif name == "viewBox":
        _view_box(value)
    elif name == "d":
        if not PATH_DATA.fullmatch(value):
            _reject()
        for token in re.findall(NUMBER, value):
            _length(token, units=("",))
    elif name.endswith("opacity"):
        _length(value, units=("",), minimum=0, maximum=1)
    elif name == "stdDeviation":
        _length(value, units=("",), minimum=0, maximum=16)
    elif name == "stroke-dasharray":
        if value != "none":
            for token in re.split(SEPARATOR, value):
                _length(token, minimum=0.01)
    elif element == "filter":
        # Object-relative filter regions are capped to keep intermediate surfaces small.
        if value.endswith("%"):
            _length(value, units=("%",), minimum=-100, maximum=200)
        else:
            _length(value, units=("",), minimum=-1, maximum=2)
    else:
        _length(value)


def svg_dimensions(data):
    """Return intrinsic geometry after validating the exact UTF-8 upload bytes."""
    if len(data) > MAX_SVG_BYTES:
        raise ValidationError("SVG files must be 256 KiB or smaller.", code="diagram_svg_size")

    stack = []
    ids = {}
    references = []
    dimensions = None
    element_count = 0
    has_shadow = False

    def start_element(qualified_name, attributes):
        nonlocal dimensions, element_count, has_shadow
        element_count += 1
        namespace, _, element = qualified_name.rpartition(" ")
        if namespace != SVG_NAMESPACE or element_count > MAX_ELEMENTS or len(stack) >= MAX_DEPTH:
            _reject()
        if stack:
            if element not in CHILDREN.get(stack[-1], ()):
                _reject()
        elif element != "svg":
            _reject()
        if element == "filter":
            has_shadow = False
        elif element == "feDropShadow":
            if has_shadow:
                _reject()
            has_shadow = True

        allowed = set(ATTRIBUTES[element].split()) | {"id"}
        if element in GRAPHICS or element in {"svg", "tspan"}:
            allowed |= PRESENTATION
        # No references from definitions, so rendering cannot recursively expand a definition.
        if element in GRAPHICS and "defs" not in stack:
            allowed.update(REFERENCES)
        for name, value in attributes.items():
            if name not in allowed or len(value) > MAX_ATTRIBUTE_LENGTH:
                _reject()
            if name in REFERENCES:
                match = LOCAL_URL.fullmatch(value.strip())
                if not match:
                    _reject()
                references.append((match[1], REFERENCES[name]))
            else:
                _validate_attribute(element, name, value.strip())
        if "id" in attributes:
            identifier = attributes["id"]
            if identifier != identifier.strip() or identifier in ids:
                _reject()
            ids[identifier] = element
        if not stack:
            dimensions = _geometry(attributes)
        stack.append(element)

    def character_data(value):
        if value.strip() and (not stack or stack[-1] not in DESCRIPTIONS | {"text", "tspan"}):
            _reject()

    def namespace_decl(_prefix, uri):
        if uri != SVG_NAMESPACE:
            _reject()

    def xml_decl(version, encoding, _standalone):
        if version != "1.0" or (encoding and encoding.lower() != "utf-8"):
            _reject()

    parser = expat.ParserCreate("UTF-8", namespace_separator=" ")
    parser.StartElementHandler = start_element
    parser.EndElementHandler = lambda _: stack.pop()
    parser.CharacterDataHandler = character_data
    parser.StartNamespaceDeclHandler = namespace_decl
    parser.XmlDeclHandler = xml_decl
    parser.StartDoctypeDeclHandler = _reject
    parser.EntityDeclHandler = _reject
    parser.ExternalEntityRefHandler = _reject
    parser.ProcessingInstructionHandler = _reject
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    try:
        parser.Parse(data.decode("utf-8-sig"), True)
    except (UnicodeDecodeError, expat.ExpatError) as error:
        raise ValidationError("Upload a well-formed UTF-8 SVG.", code="invalid_diagram_xml") from error
    if any(ids.get(identifier) != target for identifier, target in references):
        _reject()
    return dimensions

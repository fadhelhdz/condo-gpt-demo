"""Turn the model's answer into items the page can render safely.

The model's text is converted from Markdown and then sanitized, so any HTML it
writes is reduced to a small set of formatting tags. Charts and maps are never
taken from the model as HTML or JavaScript: the model returns JSON in a fenced
``chart`` or ``map`` block, this module validates it, and the page template
draws it with app-owned code. A block that fails validation is shown as a
plain error message.
"""

import html
import json
import math
import re

import markdown
import nh3
from markupsafe import Markup, escape

CHART_TYPES = ("bar", "line", "pie", "doughnut")
MAX_LABELS = 100
MAX_DATASETS = 10
MAX_MARKERS = 200
MAX_TEXT = 200

ALLOWED_TAGS = {
    "p", "br", "hr", "strong", "em", "b", "i", "code", "pre", "blockquote",
    "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6",
    "table", "thead", "tbody", "tr", "th", "td", "a", "span", "div",
}
ALLOWED_ATTRIBUTES = {"a": {"href", "title"}, "th": {"align"}, "td": {"align"}, "span": {"class"}, "div": {"class"}}

BLOCK_PATTERN = re.compile(r"```(chart|map)[ \t]*\n(.*?)\n?```", re.IGNORECASE | re.DOTALL)


class InvalidBlock(ValueError):
    """Raised when a chart or map block does not match the expected JSON."""


def render_text(text):
    """Convert Markdown to HTML and keep only safe formatting tags and links."""
    html = markdown.markdown(text, extensions=["extra", "codehilite"])
    clean = nh3.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes={"http", "https", "mailto"},
    )
    return Markup(clean)


def _text(value, name, required=True):
    if value is None and not required:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise InvalidBlock(f"{name} must be text")
    value = str(value).strip()
    if required and not value:
        raise InvalidBlock(f"{name} must not be empty")
    if len(value) > MAX_TEXT:
        raise InvalidBlock(f"{name} is longer than {MAX_TEXT} characters")
    return value


def _number(value, name, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise InvalidBlock(f"{name} must be a finite number")
    if (low is not None and value < low) or (high is not None and value > high):
        raise InvalidBlock(f"{name} must be between {low} and {high}")
    return value


def _list(value, name, limit):
    if not isinstance(value, list) or not value:
        raise InvalidBlock(f"{name} must be a non-empty list")
    if len(value) > limit:
        raise InvalidBlock(f"{name} has more than {limit} entries")
    return value


def validate_chart(spec):
    """Return a clean chart spec with only the fields the template uses."""
    if not isinstance(spec, dict):
        raise InvalidBlock("the chart must be a JSON object")
    chart_type = spec.get("type")
    if chart_type not in CHART_TYPES:
        raise InvalidBlock(f"type must be one of {', '.join(CHART_TYPES)}")
    labels = [_text(label, "each label") for label in _list(spec.get("labels"), "labels", MAX_LABELS)]
    datasets = []
    for dataset in _list(spec.get("datasets"), "datasets", MAX_DATASETS):
        if not isinstance(dataset, dict):
            raise InvalidBlock("each dataset must be a JSON object")
        data = _list(dataset.get("data"), "each dataset's data", MAX_LABELS)
        if len(data) != len(labels):
            raise InvalidBlock("each dataset must have one value per label")
        datasets.append({
            "label": _text(dataset.get("label"), "each dataset label", required=False),
            "data": [_number(value, "each data value") for value in data],
        })
    return {
        "type": chart_type,
        "title": _text(spec.get("title"), "title", required=False),
        "labels": labels,
        "datasets": datasets,
    }


def validate_map(spec):
    """Return a clean map spec with only the fields the template uses."""
    if not isinstance(spec, dict):
        raise InvalidBlock("the map must be a JSON object")
    markers = []
    for marker in _list(spec.get("markers"), "markers", MAX_MARKERS):
        if not isinstance(marker, dict):
            raise InvalidBlock("each marker must be a JSON object")
        markers.append({
            "lat": _number(marker.get("lat"), "each marker's lat", -90, 90),
            "lng": _number(marker.get("lng"), "each marker's lng", -180, 180),
            "label": _text(marker.get("label"), "each marker's label"),
        })
    return {"markers": markers}


VALIDATORS = {"chart": validate_chart, "map": validate_map}


def render_answer(text):
    """Split a model message into ``text``, ``chart`` and ``map`` items for the template."""
    items = []
    position = 0
    for match in BLOCK_PATTERN.finditer(text):
        before = text[position:match.start()].strip()
        if before:
            items.append({"kind": "text", "html": render_text(before)})
        kind = match.group(1).lower()
        try:
            spec = VALIDATORS[kind](json.loads(match.group(2)))
            items.append({"kind": kind, "spec": spec})
        except (json.JSONDecodeError, InvalidBlock) as error:
            reason = error.msg if isinstance(error, json.JSONDecodeError) else str(error)
            items.append({"kind": "text", "html": Markup("<p>") + escape(f"The {kind} could not be drawn: {reason}.") + Markup("</p>")})
        position = match.end()
    rest = text[position:].strip()
    if rest:
        items.append({"kind": "text", "html": render_text(rest)})
    return items


def answer_as_text(items):
    """A plain-text version of rendered items, for the conversation context sent back to the model."""
    parts = []
    for item in items:
        if item["kind"] == "text":
            parts.append(html.unescape(re.sub(r"<[^>]+>", "", str(item["html"]))).strip())
        else:
            parts.append(f"[{item['kind']}: {json.dumps(item['spec'])}]")
    return "\n".join(part for part in parts if part)

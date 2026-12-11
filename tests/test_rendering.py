"""Offline tests for rendering model output safely in the page."""

import json
import unittest
from unittest import mock

from langchain_core.messages import AIMessage

import rendering
import server


class StubAgent:
    """Stands in for the agent and replies with a fixed model message."""

    def __init__(self, text):
        self.text = text

    def stream(self, inputs):
        yield {"agent": {"messages": [AIMessage(content=self.text)]}}


def chart_block(spec):
    return "```chart\n" + json.dumps(spec) + "\n```"


VALID_CHART = {
    "type": "bar",
    "title": "Sales",
    "labels": ["A", "B"],
    "datasets": [{"label": "USD", "data": [1, 2.5]}],
}


class TextSanitizingTests(unittest.TestCase):
    def test_markdown_is_kept(self):
        html = str(rendering.render_text("**Bold** and a [link](https://example.com)\n\n| a | b |\n| - | - |\n| 1 | 2 |"))
        self.assertIn("<strong>Bold</strong>", html)
        self.assertIn('<a href="https://example.com" rel="noopener noreferrer">link</a>', html)
        self.assertIn("<td>1</td>", html)

    def test_scripts_handlers_and_unsafe_links_are_removed(self):
        html = str(rendering.render_text(
            'Hi <script>alert(1)</script><img src=x onerror="alert(2)">'
            '<a href="javascript:alert(3)">x</a><iframe src="https://example.com"></iframe>'
            '<p onclick="alert(4)" style="color:red">p</p>'
        ))
        for unsafe in ("<script", "alert(1)", "<img", "onerror", "javascript:", "<iframe", "onclick", "style="):
            self.assertNotIn(unsafe, html)
        self.assertIn("<p>p</p>", html)

    def test_model_html_blocks_are_shown_as_code(self):
        items = rendering.render_answer("```html\n<script>alert(1)</script>\n```")
        self.assertEqual([item["kind"] for item in items], ["text"])
        html = str(items[0]["html"])
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)


class BlockValidationTests(unittest.TestCase):
    def test_valid_chart_keeps_only_known_fields(self):
        spec = dict(VALID_CHART, onclick="alert(1)")
        spec["datasets"] = [dict(VALID_CHART["datasets"][0], backgroundColor="red")]
        items = rendering.render_answer("Here:\n" + chart_block(spec) + "\nDone.")
        self.assertEqual([item["kind"] for item in items], ["text", "chart", "text"])
        self.assertEqual(items[1]["spec"], VALID_CHART)

    def test_invalid_charts_become_error_messages(self):
        cases = {
            "type must be one of": dict(VALID_CHART, type="radar"),
            "one value per label": dict(VALID_CHART, datasets=[{"label": "x", "data": [1]}]),
            "finite number": dict(VALID_CHART, datasets=[{"label": "x", "data": [1, "2"]}]),
            "labels must be a non-empty list": dict(VALID_CHART, labels=[]),
            "longer than 200": dict(VALID_CHART, labels=["A", "B" * 201]),
            "more than 10": dict(VALID_CHART, datasets=[{"label": "x", "data": [1, 2]}] * 11),
        }
        for reason, spec in cases.items():
            with self.subTest(reason=reason):
                items = rendering.render_answer(chart_block(spec))
                self.assertEqual(items[0]["kind"], "text")
                self.assertIn(reason, str(items[0]["html"]))
        for text in ["```chart\nnot json\n```", "```chart\n[1, 2]\n```", "```chart\n{\"type\": \"bar\", \"labels\": [\"A\"], \"datasets\": [{\"data\": [NaN]}]}\n```"]:
            with self.subTest(text=text):
                self.assertEqual(rendering.render_answer(text)[0]["kind"], "text")

    def test_map_validation(self):
        good = {"markers": [{"lat": 1.5, "lng": -2, "label": "Tower"}]}
        self.assertEqual(rendering.render_answer("```map\n" + json.dumps(good) + "\n```")[0]["spec"], good)
        for marker in [{"lat": 91, "lng": 0, "label": "x"}, {"lat": 0, "lng": 0, "label": ""}, {"lat": True, "lng": 0, "label": "x"}]:
            with self.subTest(marker=marker):
                items = rendering.render_answer("```map\n" + json.dumps({"markers": [marker]}) + "\n```")
                self.assertEqual(items[0]["kind"], "text")
                self.assertIn("The map could not be drawn", str(items[0]["html"]))

    def test_error_messages_are_escaped(self):
        items = rendering.render_answer(chart_block(dict(VALID_CHART, type="<b>bar</b>")))
        self.assertNotIn("<b>", str(items[0]["html"]))


class PageRenderingTests(unittest.TestCase):
    def ask(self, model_text, environ=None):
        app = server.create_app(mode="demo", environ=environ or {}, agent=StubAgent(model_text))
        with mock.patch("builtins.print"):
            return app.test_client().post("/", data={"question": "q"}).get_data(as_text=True)

    def test_model_script_is_not_rendered(self):
        page = self.ask("Answer <script>alert('model')</script> **ok**")
        self.assertNotIn("alert('model')", page)
        self.assertIn("<strong>ok</strong>", page)

    def test_chart_labels_cannot_break_out_of_the_json(self):
        spec = dict(VALID_CHART, labels=["</script><script>alert(1)</script>", "B"])
        page = self.ask(chart_block(spec))
        self.assertNotIn("</script><script>alert(1)", page)
        self.assertIn("\\u003c/script\\u003e", page)

    def test_map_with_a_key_uses_the_app_template(self):
        settings = {
            "OPENAI_API_KEY": "k", "PG_USER": "u", "PG_PASSWORD": "p", "PG_PORT": "1",
            "PG_DB": "d", "GPLACES_API_KEY": "maps-key", "FLASK_SECRET": "s",
        }
        spec = {"markers": [{"lat": 1.0, "lng": 2.0, "label": "<b>Tower</b>"}]}
        app = server.create_app(mode="live", environ=settings, agent=StubAgent("```map\n" + json.dumps(spec) + "\n```"))
        with mock.patch("builtins.print"):
            page = app.test_client().post("/", data={"question": "q"}).get_data(as_text=True)
        self.assertIn('<div class="map" id="map-1"></div>', page)
        self.assertIn('data-map="map-1"', page)
        self.assertIn("<li>&lt;b&gt;Tower&lt;/b&gt; (1.0, 2.0)</li>", page)
        self.assertNotIn("<b>Tower</b>", page)


if __name__ == "__main__":
    unittest.main()

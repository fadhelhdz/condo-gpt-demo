"""Offline demo mode: a synthetic SQLite database with scripted OpenAI and Google Maps stand-ins.

The demo runs CondoGPT's real agent graph, system prompt, SQL tools, proper-noun
retriever, Maps tools and answer rendering. It opens its database with the same
``connect_database`` as live mode, so the prompt and the ``sql_db_schema`` tool
contain the synthetic schema and no rows. Only the external services are replaced:

- ``DemoChatModel`` stands in for OpenAI's chat model. It recognises the questions in
  ``DEMO_QUESTIONS``, requests fixed SQLite queries through the real ``sql_db_query``
  tool, and writes its answer from the rows the tool returns.
- The building lookup uses local name and address matching.
- ``DemoMapsClient`` stands in for the Google Maps client with fixed responses.
"""

import ast
import json
import sqlite3
from pathlib import Path

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy.pool import NullPool

DEMO_SQL = Path(__file__).with_name("condo_demo.sql")

# Rules from the app's prompt: only approved buildings outside the "Miami-Dade" market,
# and no blacklisted sales.
_VALID_SALES = """
    FROM core_condosale s
    JOIN core_condounit u ON u.id = s.condo_unit_id
    JOIN core_condobuilding b ON b.id = u.building_id
    JOIN core_condomarket m ON m.id = b.market_id
    WHERE s.blacklist = 0 AND b.approved = 1 AND m.name <> 'Miami-Dade'
"""

MOST_RECENT_SALE_SQL = (
    "SELECT s.sale_price, u.unit_no, b.alt_name, b.address, s.closing_date"
    + _VALID_SALES
    + "ORDER BY s.closing_date DESC LIMIT 1"
)

SALES_VOLUME_SQL = (
    "SELECT b.alt_name, b.address, SUM(s.sale_price) AS sales_volume, COUNT(*) AS sales"
    + _VALID_SALES
    + "GROUP BY b.id ORDER BY sales_volume DESC LIMIT 5"
)

BUILDING_LOCATION_SQL = (
    "SELECT alt_name, address, lat, lon FROM core_condobuilding "
    "WHERE alt_name = 'Example Tower' AND approved = 1"
)

BUILDINGS_MAP_SQL = (
    "SELECT b.alt_name, b.address, b.lat, b.lon FROM core_condobuilding b "
    "JOIN core_condomarket m ON m.id = b.market_id "
    "WHERE b.approved = 1 AND m.name <> 'Miami-Dade' ORDER BY b.id"
)

DEMO_AIRPORT = "Demo International Airport"

DEMO_QUESTIONS = (
    "What is the most recent sale?",
    "Which building has the highest sales volume?",
    "Show a chart of sales volume by building",
    "Show a map of the buildings",
    "How far is Example Tower from the airport?",
    "Find building Example Tower",
)


def build_demo_database(path):
    """Create (or recreate) the synthetic SQLite database at ``path``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    with sqlite3.connect(path) as connection:
        connection.executescript(DEMO_SQL.read_text(encoding="utf-8"))
    connection.close()
    return path


def _rows(text):
    """Parse the text returned by the SQL tool into a list of row tuples."""
    try:
        rows = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return None
    return rows if isinstance(rows, list) else None


def _money(value):
    return f"${value:,.0f}"


def _question_text(content):
    """The newest question, also when the server adds earlier conversation to the prompt."""
    text = str(content)
    if "New question:" in text:
        text = text.split("New question:", 1)[1].split("\n", 1)[0]
    return text.strip()


def building_lookup_sql(building_ids):
    ids = ", ".join(f"{building_id:d}" for building_id in building_ids)
    return (
        "SELECT b.id, b.alt_name, b.address FROM core_condobuilding b "
        "JOIN core_condomarket m ON m.id = b.market_id "
        f"WHERE b.approved = 1 AND m.name <> 'Miami-Dade' AND b.id IN ({ids}) ORDER BY b.id"
    )


def _find_building(query, results):
    if not results:
        return "search_proper_nouns", {"query": query}
    if len(results) == 1:
        matches = json.loads(results[0])
        if not matches:
            return "No building matched. Try a fuller name or street address."
        return "sql_db_query", {"query": building_lookup_sql(match["id"] for match in matches)}
    rows = _rows(results[1])
    if not rows:
        return "The matched building is unavailable in the demo."
    if len(rows) > 1:
        choices = "\n".join(f"- {name} ({address})" if name else f"- {address}" for _, name, address in rows)
        return "Which building did you mean?\n\n" + choices
    _, name, address = rows[0]
    return f"Found **{name}** ({address})." if name else f"Found **{address}**."


def _plan(question, results):
    """Return the next tool call as ``(name, args)``, or the final answer as a string."""
    q = question.lower()

    if q == "find building" or q.startswith("find building "):
        return _find_building(question[len("find building"):].strip(), results)

    if "recent sale" in q:
        if not results:
            return "sql_db_query", {"query": MOST_RECENT_SALE_SQL}
        rows = _rows(results[0])
        if not rows:
            return f"The demo query did not return a sale: {results[0]}"
        price, unit_no, alt_name, address, closing_date = rows[0]
        return (
            f"The most recent sale is unit **{unit_no}** in **{alt_name}** ({address}), "
            f"which closed on {closing_date} for **{_money(price)}**."
        )

    if "sales volume" in q:
        if not results:
            return "sql_db_query", {"query": SALES_VOLUME_SQL}
        rows = _rows(results[0])
        if not rows:
            return f"The demo query did not return any sales: {results[0]}"
        if "chart" in q or "graph" in q:
            # The chart format the prompt asks for: JSON that the app validates and draws.
            chart = {
                "type": "bar",
                "title": "Sales volume by building",
                "labels": [row[0] for row in rows],
                "datasets": [{"label": "Sales volume (USD)", "data": [row[2] for row in rows]}],
            }
            return "```chart\n" + json.dumps(chart) + "\n```"
        top_name, top_address, top_volume, top_sales = rows[0]
        table = "\n".join(
            f"| {name} | {address} | {_money(volume)} | {sales} |" for name, address, volume, sales in rows
        )
        return (
            f"**{top_name}** ({top_address}) has the highest sales volume: "
            f"{_money(top_volume)} across {top_sales} sales.\n\n"
            "| Building | Address | Sales volume | Sales |\n| --- | --- | --- | --- |\n" + table
        )

    if "airport" in q or "how far" in q:
        if not results:
            return "sql_db_query", {"query": BUILDING_LOCATION_SQL}
        if len(results) == 1:
            rows = _rows(results[0])
            if not rows:
                return f"The demo query did not find Example Tower: {results[0]}"
            _, _, lat, lon = rows[0]
            return "google_maps_directions", {"origin": f"{lat},{lon}", "destination": DEMO_AIRPORT}
        name, address, _, _ = _rows(results[0])[0]
        return f"From **{name}** ({address}): {results[1]}."

    if "map" in q:
        if not results:
            return "sql_db_query", {"query": BUILDINGS_MAP_SQL}
        rows = _rows(results[0])
        if not rows:
            return f"The demo query did not return any buildings: {results[0]}"
        markers = [{"lat": lat, "lng": lon, "label": f"{name} - {address}"} for name, address, lat, lon in rows]
        return "```map\n" + json.dumps({"markers": markers}) + "\n```"

    examples = "\n".join(f"- {example}" for example in DEMO_QUESTIONS)
    return (
        "This is the offline demo, which uses synthetic data and scripted responses instead of OpenAI. "
        "It can answer these questions:\n\n" + examples
    )


class DemoChatModel(BaseChatModel):
    """Scripted stand-in for ChatOpenAI that drives the real agent tools."""

    @property
    def _llm_type(self):
        return "condo-gpt-demo"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        start = max(i for i, message in enumerate(messages) if isinstance(message, HumanMessage))
        question = _question_text(messages[start].content)
        results = [m.content for m in messages[start + 1:] if isinstance(m, ToolMessage)]

        step = _plan(question, results)
        if isinstance(step, tuple):
            name, args = step
            message = AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"demo-call-{len(results)}"}])
        else:
            message = AIMessage(content=step)
        return ChatResult(generations=[ChatGeneration(message=message)])


class DemoMapsClient:
    """Stand-in for googlemaps.Client with fixed responses. Records the calls it receives."""

    def __init__(self):
        self.calls = []

    def geocode(self, address):
        self.calls.append(("geocode", address))
        return [{"geometry": {"location": {"lat": 10.1500, "lng": -20.2500}}}]

    def directions(self, origin, destination, mode="driving"):
        self.calls.append(("directions", origin, destination, mode))
        return [{"legs": [{"distance": {"text": "12.4 km"}, "duration": {"text": "19 mins"}}]}]


def create_demo_agent(db_path, maps_client=None):
    """Build the database at ``db_path`` and return CondoGPT's agent wired to the stand-ins."""
    from main import build_agent, connect_database

    build_demo_database(db_path)
    # NullPool closes each connection after use, so the file is not held open between requests.
    db = connect_database(f"sqlite:///{Path(db_path).as_posix()}", poolclass=NullPool)
    return build_agent(
        db,
        DemoChatModel(),
        maps_client=maps_client or DemoMapsClient(),
        local_building_lookup=True,
    )

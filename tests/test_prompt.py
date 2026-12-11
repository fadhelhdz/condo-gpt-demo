"""Offline checks that the system prompts and schema inspection contain no database rows.

Live and demo mode build the prompt's table section from the database's CREATE TABLE
statements. These tests build both prompts against local SQLite files that hold
recognisable rows, and check that no row reaches the prompt or the agent's
``sql_db_schema`` tool. Network connections are blocked while they run.
"""

import os
import re
import socket
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from langchain_community.utilities.sql_database import SQLDatabase
from langchain_core.embeddings import DeterministicFakeEmbedding
from sqlalchemy.pool import NullPool

import main
import prefix
import server
from demo import DEMO_SQL, DemoChatModel, DemoMapsClient, build_demo_database
from tools import setup_tools

ROOT = Path(__file__).resolve().parents[1]

# A stand-in for the live database, with the tables the live prompt describes, one table
# it does not describe, and a recognisable value in every row.
LIVE_FIXTURE_SQL = """
CREATE TABLE core_condomarket (id INTEGER PRIMARY KEY, name VARCHAR(255) NOT NULL);
CREATE TABLE core_condobuilding (
    id INTEGER PRIMARY KEY, address VARCHAR(255) NOT NULL, alt_name VARCHAR(255),
    market_id INTEGER REFERENCES core_condomarket (id), approved BOOLEAN NOT NULL
);
CREATE TABLE core_condounit (
    id INTEGER PRIMARY KEY, unit_no VARCHAR(20), building_id INTEGER REFERENCES core_condobuilding (id)
);
CREATE TABLE core_condosale (
    id VARCHAR(255) PRIMARY KEY, sale_price INTEGER, closing_date DATE,
    condo_unit_id INTEGER REFERENCES core_condounit (id), blacklist BOOLEAN NOT NULL
);
CREATE TABLE core_principal (id INTEGER PRIMARY KEY, name VARCHAR(255) NOT NULL);
CREATE TABLE core_condosale_buyers (id INTEGER PRIMARY KEY, condosale_id VARCHAR(255), principal_id INTEGER);
CREATE TABLE core_condosale_sellers (id INTEGER PRIMARY KEY, condosale_id VARCHAR(255), principal_id INTEGER);
CREATE TABLE core_condounit_current_owners (id INTEGER PRIMARY KEY, condounit_id INTEGER, principal_id INTEGER);
CREATE TABLE django_session (session_key VARCHAR(40) PRIMARY KEY, session_data TEXT);

INSERT INTO core_condomarket VALUES (1, 'Fixture Row Market');
INSERT INTO core_condobuilding VALUES (1, '999 Fixture Row Avenue', 'Fixture Row Tower', 1, 1);
INSERT INTO core_condounit VALUES (1, 'FIXTURE-UNIT', 1);
INSERT INTO core_condosale VALUES ('FIXTURE-SALE-ROW', 8765432, '2001-02-03', 1, 0);
INSERT INTO core_principal VALUES (1, 'FIXTURE PRINCIPAL ROW');
INSERT INTO core_condosale_buyers VALUES (1, 'FIXTURE-SALE-ROW', 1);
INSERT INTO core_condosale_sellers VALUES (1, 'FIXTURE-SALE-ROW', 1);
INSERT INTO core_condounit_current_owners VALUES (1, 1, 1);
INSERT INTO django_session VALUES ('fixture-session-key', 'FIXTURE SESSION DATA');
"""
LIVE_FIXTURE_VALUES = re.findall(r"'([^']{6,})'", LIVE_FIXTURE_SQL)

# The text values in the synthetic demo rows, such as 'Example Tower' and 'DEMO-S05'.
DEMO_ROW_VALUES = re.findall(
    r"'([^']{3,})'",
    "".join(re.findall(r"INSERT INTO .*?;", DEMO_SQL.read_text(encoding="utf-8"), re.DOTALL)),
)

_network_guard = None


def setUpModule():
    global _network_guard

    def refuse(*args, **kwargs):
        raise AssertionError("tests must not open network connections")

    _network_guard = mock.patch.object(socket.socket, "connect", refuse)
    _network_guard.start()


def tearDownModule():
    _network_guard.stop()


def sqlite_uri(path):
    return f"sqlite:///{Path(path).as_posix()}"


def capture_demo_prompt():
    """Ask the demo app a question and return the system prompt its model receives."""
    received = []
    original = DemoChatModel._generate

    def record(model, messages, *args, **kwargs):
        received.append(messages[0].content)
        return original(model, messages, *args, **kwargs)

    with tempfile.TemporaryDirectory() as tmp, mock.patch("builtins.print"), \
            mock.patch.object(DemoChatModel, "_generate", record):
        app = server.create_app(mode="demo", environ={}, demo_db_path=str(Path(tmp) / "demo.sqlite"))
        app.test_client().post("/", data={"question": "What is the most recent sale?"})
    return received[0]


def build_live_prompt(directory):
    """Build the live prompt the way create_live_agent does, against the SQLite stand-in."""
    path = Path(directory) / "live.sqlite"
    with sqlite3.connect(path) as connection:
        connection.executescript(LIVE_FIXTURE_SQL)
    connection.close()
    db = main.connect_database(sqlite_uri(path), poolclass=NullPool)
    # The stand-in holds the rows, so their absence from the prompt is meaningful.
    stored = db.run("SELECT name FROM core_principal") + db.run("SELECT address FROM core_condobuilding")
    assert "FIXTURE PRINCIPAL ROW" in stored and "999 Fixture Row Avenue" in stored
    return main.build_system_prompt(db, main.LIVE_TABLES)


class PromptTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.demo_prompt = capture_demo_prompt()
        with tempfile.TemporaryDirectory() as tmp:
            cls.live_prompt = build_live_prompt(tmp)
        cls.prompts = {"demo": cls.demo_prompt, "live": cls.live_prompt}

    def table_section(self, prompt):
        marker = "Only use the following tables:"
        self.assertEqual(prompt.count(marker), 1)
        return prompt.split(marker, 1)[1]


class NoExampleRowsTests(PromptTestCase):
    """Neither prompt carries example rows."""

    def test_prompt_sources_hold_no_table_section(self):
        self.assertEqual([name for name in vars(prefix) if name.isupper()], ["SQL_INSTRUCTIONS"])
        for name in ("prefix.py", "boilerplate.py"):
            source = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("rows from", source, name)
            self.assertIsNone(re.search(r"CREATE TABLE \w+ \(", source), name)

    def test_table_sections_are_create_table_statements_only(self):
        for mode, prompt in self.prompts.items():
            with self.subTest(mode=mode):
                self.assertNotIn("rows from", prompt)
                self.assertNotIn("/*", prompt)
                section = self.table_section(prompt)
                self.assertIn("CREATE TABLE core_condosale (", section)
                leftover = re.sub(r"CREATE TABLE \w+ \(.*?\n\)", "", section, flags=re.DOTALL)
                self.assertEqual(leftover.strip(), "")

    def test_rules_are_shared_by_both_prompts(self):
        rules = self.demo_prompt.split("Only use the following tables:", 1)[0]
        self.assertIn("Never write HTML or JavaScript for charts or maps.", rules)
        self.assertNotIn("{table_names}", rules)
        self.assertNotIn("{holding_period_boilerplate}", rules)
        live_rules = self.live_prompt.split("Only use the following tables:", 1)[0]
        # Only the list of table names differs between the two.
        strip_names = lambda text: re.sub(r"following tables: \[.*?\]", "", text)
        self.assertEqual(strip_names(rules), strip_names(live_rules))

    def test_demo_prompt_has_no_synthetic_rows(self):
        self.assertIn("Example Tower", DEMO_ROW_VALUES)
        for value in DEMO_ROW_VALUES:
            self.assertNotIn(value, self.demo_prompt)

    def test_live_prompt_has_no_rows_and_describes_the_live_tables(self):
        for value in LIVE_FIXTURE_VALUES:
            self.assertNotIn(value, self.live_prompt)
        described = re.findall(r"CREATE TABLE (\w+) \(", self.table_section(self.live_prompt))
        self.assertCountEqual(described, main.LIVE_TABLES)


class SchemaInspectionTests(unittest.TestCase):
    """The agent's schema tool and the database connections return no sample rows."""

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db_path = build_demo_database(self.tmp / "demo.sqlite")

    def test_schema_tool_returns_create_table_statements_only(self):
        db = main.connect_database(sqlite_uri(self.db_path), poolclass=NullPool)
        tools = setup_tools(
            db, DemoChatModel(), embeddings=DeterministicFakeEmbedding(size=64), maps_client=DemoMapsClient()
        )
        schema_tool = next(tool for tool in tools if tool.name == "sql_db_schema")
        output = schema_tool.invoke("core_condosale, core_condobuilding")
        self.assertIn("CREATE TABLE core_condosale (", output)
        self.assertIn("CREATE TABLE core_condobuilding (", output)
        self.assertNotIn("rows from", output)
        self.assertNotIn("/*", output)
        for value in DEMO_ROW_VALUES:
            self.assertNotIn(value, output)

    def test_langchain_default_would_include_rows(self):
        # Shows what the setting prevents: SQLDatabase adds sample rows unless told not to.
        default = SQLDatabase.from_uri(sqlite_uri(self.db_path), engine_args={"poolclass": NullPool})
        self.assertIn("rows from core_condosale table", default.get_table_info(["core_condosale"]))
        self.assertTrue(main.includes_sample_rows(default))
        self.assertFalse(main.includes_sample_rows(main.connect_database(sqlite_uri(self.db_path), poolclass=NullPool)))

    def test_agent_refuses_a_database_that_includes_rows(self):
        default = SQLDatabase.from_uri(sqlite_uri(self.db_path), engine_args={"poolclass": NullPool})
        with self.assertRaisesRegex(ValueError, "no sample rows"):
            main.build_agent(default, DemoChatModel(), embeddings=DeterministicFakeEmbedding(size=64),
                             maps_client=DemoMapsClient())

    def test_live_agent_connects_without_sample_rows(self):
        settings = {"PG_USER": "condo", "PG_PASSWORD": "test-password", "PG_PORT": "5432", "PG_DB": "condo"}
        with mock.patch.dict(os.environ, settings), \
                mock.patch.object(SQLDatabase, "from_uri") as from_uri, \
                mock.patch("langchain_openai.ChatOpenAI") as chat_model, \
                mock.patch("main.build_agent") as build_agent:
            main.create_live_agent()
        self.assertEqual(from_uri.call_args.kwargs["sample_rows_in_table_info"], 0)
        build_agent.assert_called_once_with(from_uri.return_value, chat_model.return_value,
                                            table_names=main.LIVE_TABLES)


if __name__ == "__main__":
    unittest.main()

"""Offline tests for CondoGPT: demo startup, sample requests and live-mode configuration.

Network connections are blocked for the whole module, so a test fails if anything
tries to reach OpenAI, Google Maps or a database server.
"""

import os
import socket
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import main
import server
from demo import DEMO_AIRPORT, DemoMapsClient, build_demo_database, create_demo_agent

LIVE_SETTINGS = {
    "OPENAI_API_KEY": "test-openai-key",
    "PG_USER": "condo",
    "PG_PASSWORD": "test-password",
    "PG_PORT": "5432",
    "PG_DB": "condo",
    "GPLACES_API_KEY": "test-maps-key",
    "FLASK_SECRET": "test-secret",
}

_network_guard = None


def setUpModule():
    global _network_guard

    def refuse(*args, **kwargs):
        raise AssertionError("tests must not open network connections")

    _network_guard = mock.patch.object(socket.socket, "connect", refuse)
    _network_guard.start()


def tearDownModule():
    _network_guard.stop()


class DemoTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db_path = self.tmp / "condo_demo.sqlite"
        self.maps = DemoMapsClient()
        agent = create_demo_agent(self.db_path, maps_client=self.maps)
        self.app = server.create_app(mode="demo", environ={}, agent=agent)
        self.client = self.app.test_client()
        self.enterContext(mock.patch("builtins.print"))  # The app prints SQL and tool traces.

    def ask(self, question):
        response = self.client.post("/", data={"question": question})
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)


class StartupTests(DemoTestCase):
    def test_demo_starts_without_credentials_and_renders_the_page(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn("<h1>CondoGPT</h1>", page)
        self.assertIn("Offline demo: synthetic data", page)
        self.assertNotIn("maps.googleapis.com", page)
        self.assertNotIn("cdn.jsdelivr.net", page)
        self.assertEqual(self.app.config["CONDO_GPT_MODE"], "demo")

    def test_demo_mode_can_be_selected_by_environment_variable(self):
        app = server.create_app(environ={"CONDO_GPT_MODE": "demo", "CONDO_GPT_DEMO_DB": str(self.tmp / "env.sqlite")})
        self.assertEqual(app.config["CONDO_GPT_MODE"], "demo")
        self.assertTrue((self.tmp / "env.sqlite").exists())

    def test_demo_database_is_the_synthetic_one(self):
        with sqlite3.connect(self.db_path) as connection:
            counts = {
                table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("core_condomarket", "core_condobuilding", "core_condounit", "core_condosale")
            }
        connection.close()
        self.assertEqual(counts, {"core_condomarket": 2, "core_condobuilding": 3, "core_condounit": 9, "core_condosale": 12})

    def test_unknown_mode_is_rejected(self):
        with self.assertRaisesRegex(server.ConfigurationError, "must be one of live, demo"):
            server.create_app(mode="staging", environ={})


class SampleRequestTests(DemoTestCase):
    def test_most_recent_sale_comes_from_the_database(self):
        page = self.ask("What is the most recent sale?")
        self.assertIn(
            "The most recent sale is unit <strong>PH1</strong> in <strong>Example Tower</strong> "
            "(100 Example Avenue), which closed on 2024-03-15 for <strong>$2,450,000</strong>.",
            page,
        )
        # A blacklisted sale and a sale in an unapproved building are newer, but excluded.
        self.assertNotIn("9,999,999", page)
        self.assertNotIn("2024-06-01", page)

    def test_answer_follows_changes_to_the_database(self):
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("UPDATE core_condosale SET blacklist = 1 WHERE id = 'DEMO-S05'")
        connection.close()
        page = self.ask("What is the most recent sale?")
        self.assertIn("unit <strong>3C</strong> in <strong>Sample Residences</strong>", page)
        self.assertIn("2023-12-12", page)

    def test_sales_volume_table(self):
        page = self.ask("Which building has the highest sales volume?")
        self.assertIn("<strong>Example Tower</strong> (100 Example Avenue) has the highest sales volume: $4,720,000 across 5 sales.", page)
        self.assertIn("<td>Sample Residences</td>", page)
        self.assertIn("<td>$2,025,000</td>", page)
        self.assertNotIn("Demo Lofts", page)

    def test_chart_is_drawn_by_the_app_from_validated_json(self):
        page = self.ask("Show a chart of sales volume by building")
        self.assertIn('<canvas id="chart-1"></canvas>', page)
        self.assertIn('<script type="application/json" data-chart="chart-1">', page)
        self.assertIn('"labels": ["Example Tower", "Sample Residences"]', page)
        self.assertIn('"data": [4720000, 2025000]', page)
        self.assertNotIn("```", page)

    def test_map_lists_markers_without_a_maps_key(self):
        page = self.ask("Show a map of the buildings")
        self.assertIn("The map needs a Google Maps key", page)
        self.assertIn("<li>Example Tower - 100 Example Avenue (10.1001, -20.2001)</li>", page)
        self.assertIn("<li>Sample Residences - 200 Sample Street (10.1102, -20.2103)</li>", page)
        self.assertNotIn("Demo Lofts", page)
        self.assertNotIn("data-map=", page)

    def test_directions_use_the_maps_stand_in(self):
        page = self.ask("How far is Example Tower from the airport?")
        self.assertEqual(self.maps.calls, [("directions", "10.1001,-20.2001", DEMO_AIRPORT, "driving")])
        self.assertIn("is 12.4 km, and it takes approximately 19 mins by car", page)

    def test_building_lookup_resolves_typos_and_partial_addresses(self):
        self.assertIn("Found <strong>Example Tower</strong> (100 Example Avenue).",
                      self.ask("Find building Exampel Tower"))
        self.assertIn("Found <strong>Sample Residences</strong> (200 Sample Street).",
                      self.ask("Find building 200 Sample"))

    def test_building_lookup_uses_sql_eligibility_rules(self):
        self.assertIn("The matched building is unavailable in the demo.", self.ask("Find building Demo Lofts"))

    def test_building_lookup_reads_the_selected_sqlite_row(self):
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("UPDATE core_condobuilding SET address = '105 Example Avenue' WHERE id = 1")
        connection.close()
        self.assertIn("Found <strong>Example Tower</strong> (105 Example Avenue).",
                      self.ask("Find building Exampel Tower"))

    def test_building_lookup_reports_no_match_for_a_conflicting_house_number(self):
        self.assertIn("No building matched.", self.ask("Find building 999 Example Ave"))

    def use_shared_street_fixture(self):
        def add_building(path):
            build_demo_database(path)
            with sqlite3.connect(path) as connection:
                connection.execute("INSERT INTO core_condomarket (id, name) VALUES (3, 'Miami-Dade')")
                connection.executemany(
                    "INSERT INTO core_condobuilding (id, address, alt_name, market_id, approved) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        (4, "110 Example Avenue", "West Tower", 1, 1),
                        (5, "120 Example Avenue", "Unapproved Tower", 1, 0),
                        (6, "130 Example Avenue", "Excluded Market Tower", 3, 1),
                    ),
                )
            connection.close()

        with mock.patch("demo.build_demo_database", side_effect=add_building):
            agent = create_demo_agent(self.db_path, maps_client=self.maps)
        self.client = server.create_app(mode="demo", environ={}, agent=agent).test_client()

    def test_building_lookup_asks_for_a_house_number_on_a_shared_street(self):
        self.use_shared_street_fixture()
        page = self.ask("Find building Example Avenue")
        self.assertIn("Which building did you mean?", page)
        self.assertIn("Example Tower (100 Example Avenue)", page)
        self.assertIn("West Tower (110 Example Avenue)", page)
        for excluded in ("Unapproved Tower", "120 Example Avenue", "Excluded Market Tower", "130 Example Avenue"):
            self.assertNotIn(excluded, page)

    def test_building_lookup_resolves_a_shared_street_with_only_one_eligible_building(self):
        self.use_shared_street_fixture()
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("UPDATE core_condobuilding SET approved = 0 WHERE id = 4")
        connection.close()
        page = self.ask("Find building Example Avenue")
        self.assertIn("Found <strong>Example Tower</strong> (100 Example Avenue).", page)
        self.assertNotIn("Which building did you mean?", page)

    def test_follow_up_question_uses_conversation_history(self):
        self.ask("What is the most recent sale?")
        with self.client.session_transaction() as session:
            self.assertEqual(len(session["conversation_history"]), 1)
        page = self.ask("Which building has the highest sales volume?")
        self.assertIn("$4,720,000 across 5 sales", page)

    def test_unsupported_question_lists_the_demo_questions(self):
        page = self.ask("What is the weather?")
        self.assertIn("It can answer these questions", page)
        self.assertIn("<li>How far is Example Tower from the airport?</li>", page)

    def test_clear_memory_empties_the_history(self):
        self.ask("What is the most recent sale?")
        self.client.post("/", data={"sign_out": "true"})
        with self.client.session_transaction() as session:
            self.assertNotIn("conversation_history", session)


class LiveConfigurationTests(unittest.TestCase):
    def test_missing_live_settings_are_listed_by_name(self):
        with mock.patch("main.create_live_agent") as create_live_agent:
            with self.assertRaises(server.ConfigurationError) as caught:
                server.create_app(mode="live", environ={})
        message = str(caught.exception)
        for name in main.LIVE_ENV_VARS:
            self.assertIn(name, message)
        self.assertIn("CONDO_GPT_MODE=demo", message)
        create_live_agent.assert_not_called()

    def test_only_the_missing_settings_are_reported_without_values(self):
        partial = {key: value for key, value in LIVE_SETTINGS.items() if key not in ("OPENAI_API_KEY", "PG_PASSWORD")}
        with self.assertRaises(server.ConfigurationError) as caught:
            server.create_app(environ=partial)  # Live is the default mode.
        message = str(caught.exception)
        self.assertIn("OPENAI_API_KEY, PG_PASSWORD.", message)
        self.assertNotIn("PG_USER", message)
        for value in partial.values():
            self.assertNotIn(value, message)

    def test_empty_values_count_as_missing(self):
        settings = dict(LIVE_SETTINGS, FLASK_SECRET="")
        with self.assertRaisesRegex(server.ConfigurationError, "variables: FLASK_SECRET\\."):
            server.create_app(mode="live", environ=settings)

    def test_complete_live_settings_build_the_live_agent(self):
        with mock.patch("main.create_live_agent") as create_live_agent:
            app = server.create_app(mode="live", environ=LIVE_SETTINGS)
        create_live_agent.assert_called_once_with()
        self.assertEqual(app.secret_key, "test-secret")
        page = app.test_client().get("/").get_data(as_text=True)
        self.assertIn("maps.googleapis.com/maps/api/js?key=test-maps-key", page)
        self.assertNotIn("Offline demo", page)


class ImportTests(unittest.TestCase):
    def test_modules_import_without_credentials(self):
        import importlib

        with mock.patch.dict(os.environ, {}, clear=True):
            for module in (main, server, importlib.import_module("tools")):
                importlib.reload(module)


if __name__ == "__main__":
    unittest.main()

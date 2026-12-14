# CondoGPT

CondoGPT is a Flask chat app that answers questions about condominium buildings, units and sales. A LangGraph ReAct agent turns each question into SQL, runs it with LangChain's SQL tools and writes the answer. It can also look up coordinates and driving distances with Google Maps, and answer with charts or maps that the app draws from validated data.

The app runs in one of two modes:

- **Live**: uses PostgreSQL, OpenAI (`gpt-4o-mini` and OpenAI embeddings) and the Google Maps API. This is the default mode.
- **Demo**: runs offline with a small synthetic database and scripted stand-ins for OpenAI and Google Maps. It needs no credentials.

The demo and the offline tests are what this repository verifies. Live mode has not been run against real services; see [Not verified in live mode](#not-verified-in-live-mode). All data in the repository is synthetic.

## Code

| File | Content |
| --- | --- |
| [`server.py`](server.py) | Flask app factory `create_app()`, mode selection and the chat page |
| [`main.py`](main.py) | Agent setup (`build_agent`, `create_live_agent`), the schema-only database connection and prompt (`connect_database`, `build_system_prompt`), live settings check, and processing of the agent's answers |
| [`tools.py`](tools.py) | SQL toolkit, proper-noun retriever and Google Maps geocoding and directions tools |
| [`building_lookup.py`](building_lookup.py) | Local building-name and address matching |
| [`prefix.py`](prefix.py), [`boilerplate.py`](boilerplate.py) | The agent's rules (`SQL_INSTRUCTIONS`) and example SQL. They hold no table definitions or rows |
| [`rendering.py`](rendering.py) | Sanitizing of the model's text and validation of its chart and map data |
| [`templates/index.html`](templates/index.html) | Chat page |
| [`demo/`](demo/__init__.py) | Demo mode: synthetic database ([`condo_demo.sql`](demo/condo_demo.sql)) and the OpenAI and Maps stand-ins |
| [`tests/`](tests/test_app.py) | Offline tests: app and demo ([`test_app.py`](tests/test_app.py)), prompt and schema inspection ([`test_prompt.py`](tests/test_prompt.py)), rendering ([`test_rendering.py`](tests/test_rendering.py)) |

## Offline Demo

Python 3.11 is used. These are the commands verified on Windows with [uv](https://docs.astral.sh/uv/) in Git Bash:

```bash
git clone https://github.com/fadhelhdz/condo-gpt-demo.git
cd condo-gpt-demo
uv venv --python 3.11 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
CONDO_GPT_MODE=demo .venv/Scripts/flask.exe --app server run
```

Open http://127.0.0.1:5000 and ask one of the demo questions:

| Question | Demo answer |
| --- | --- |
| What is the most recent sale? | Unit PH1 in Example Tower (100 Example Avenue), closed on 2024-03-15 for $2,450,000 |
| Which building has the highest sales volume? | Example Tower, $4,720,000 across 5 sales, with a table of buildings |
| Show a chart of sales volume by building | A bar chart of the two approved buildings |
| Show a map of the buildings | The two approved buildings' markers, listed because the demo has no Google Maps key |
| How far is Example Tower from the airport? | 12.4 km, about 19 minutes by car, from the Maps stand-in |
| Find building Exampel Tower | Example Tower (100 Example Avenue), fetched from SQLite |

Other questions get a list of the supported ones. At startup, the demo builds its database at `instance/condo_demo.sqlite`, which is Git-ignored. Set `CONDO_GPT_DEMO_DB` to use another path.

### What the demo replaces

The demo runs the app's agent graph, system prompt, SQL tools, Maps tools and answer processing with local data and tools.

| Integration | Live | Demo |
| --- | --- | --- |
| Database | PostgreSQL | SQLite file built from [`demo/condo_demo.sql`](demo/condo_demo.sql) |
| Chat model | OpenAI `gpt-4o-mini` | `DemoChatModel` recognises the demo questions and writes answers from the rows returned by `sql_db_query` |
| Building lookup | FAISS with OpenAI embeddings | Normalized exact and fuzzy matching against local building names and addresses |
| Geocoding and directions | Google Maps client | `DemoMapsClient` with fixed coordinates and a fixed distance |
| Google Maps script in the page | Loaded with `GMAPS_API_KEY` | Not loaded |
| Charts | Chart.js | The page draws the sales volume bar chart directly on a canvas |
| System prompt | Shared rules and the `CREATE TABLE` statements of the eight tables in `main.LIVE_TABLES`, read from PostgreSQL | Shared rules and the `CREATE TABLE` statements read from the synthetic database |

The synthetic database was written by hand. Its table and column names follow the original application's schema, reduced to the columns the demo uses. All markets, buildings, addresses, coordinates and sales are invented. It includes a blacklisted sale and a building that is not approved, so the answers show that the app's filtering rules are applied.

Both modes open their database with `main.connect_database`, which sets LangChain's `sample_rows_in_table_info` to 0. LangChain's default adds three rows per table to its table info, which is used for the system prompt and returned by the agent's `sql_db_schema` tool. With the setting at 0, both contain only `CREATE TABLE` statements. `build_agent` refuses a database opened without it.

### What the demo verifies

The demo shows that the app's own code works end to end without external services:

- the Flask app starts without credentials and runs the agent graph, system prompt, SQL tools, local building retriever and Maps stand-ins;
- the tool calls run real SQL against a database, and the answers come from the rows the queries return, with blacklisted sales and unapproved buildings filtered out;
- chart and map answers are validated and drawn by the app, not by HTML from the model;
- the prompt and the schema tool contain table definitions and no rows.

`DemoChatModel` uses scripted queries. The benchmark below measures building lookup on that offline path.

### Building lookup benchmark

```bash
.venv/Scripts/python -m demo.benchmark_retrieval
```

The benchmark seeds an in-memory SQLite database with the three demo buildings and four additional synthetic buildings. It uses 32 fixed queries covering stored aliases (`alt_name`), shortened names, partial or abbreviated addresses, typos, ambiguous matches and unknown inputs. It prints the expected building ID and each method's candidates for every query.

The FAISS baseline uses the previous demo index, which strips standalone numbers and uses 64-dimensional `DeterministicFakeEmbedding` vectors. Its first result counts as a top-1 hit if the returned text maps to exactly the expected building. Exact matching normalizes case, punctuation and address suffix abbreviations. Fuzzy matching adds whole-token fragments and character similarity and keeps house numbers. It returns candidates that tie or score within 0.05 of each other. Character similarity must reach 0.78. Both local methods use the same names and addresses.

| Query type | FAISS top-1 | Exact top-1 | Fuzzy top-1 |
| --- | ---: | ---: | ---: |
| Alias | 2/7 | 4/7 | 6/7 |
| Address | 1/8 | 5/8 | 8/8 |
| Typo | 1/7 | 0/7 | 7/7 |
| **Overall** | **4/22 (18.2%)** | **9/22 (40.9%)** | **21/22 (95.5%)** |
| Correct SQLite result | 4/22 | 9/22 | 21/22 |

For a selected ID, the benchmark runs the same lookup SQL as `Find building` and checks the returned ID, name and full address. A successful check requires the expected ID and the expected SQL result. The query `110 Example Ave.` selects Example Tower West at 110 Example Avenue. Selecting the unapproved Demo Lofts correctly yields zero rows.

The benchmark uses the same rule for all three methods. Zero candidate IDs or multiple candidate IDs count as no unique selection. A FAISS result can map to several buildings when they share a name or a street address with the house number removed.

| Queries requiring no selection | FAISS | Exact | Fuzzy |
| --- | ---: | ---: | ---: |
| Ambiguous | 3/6 | 6/6 | 6/6 |
| Unknown | 0/4 | 4/4 | 3/4 |

The fuzzy matcher returns both candidates for queries such as `Example Avenue` and `Harbor House`. In the demo, SQLite applies the approval and market filters before the app displays candidates. One eligible result is shown directly, and multiple eligible results prompt for clarification. The matcher leaves `ET` unresolved because the database has no alias for that acronym, and it incorrectly resolves `Sample Residences North` to Sample Residences. Other unlisted aliases and near-miss names can fail for the same reasons. The scores describe this small synthetic fixture and its fake-embedding baseline. Live mode continues to use FAISS with OpenAI embeddings.

## Rendering Model Output

The page does not trust HTML from the model:

- The model's text is converted from Markdown and then sanitized with [nh3](https://github.com/messense/nh3). Only formatting tags, tables and `http`, `https` and `mailto` links remain. Scripts, event handlers, styles, images and iframes are removed. An `html` code block from the model is shown as code.
- The prompt asks for charts and maps as JSON in a fenced `chart` or `map` block, not as HTML or JavaScript. [`rendering.py`](rendering.py) validates it:
  - chart types are limited to bar, line, pie and doughnut;
  - data values must be finite numbers, one per label;
  - marker coordinates must be in range;
  - text fields are length-limited.

  Only the known fields are kept, and a block that fails validation is shown as an error message.
- The page template draws charts and maps with its own JavaScript from that JSON. The JSON is embedded with Jinja's `tojson`, which escapes `<`, `>` and `&`.

## Tests

```bash
.venv/Scripts/python -m unittest -v
```

The tests run offline. The app and prompt test modules block network connections. They check:

- **Startup:** the demo starts without credentials, renders the page without the Google Maps script, can be selected with `CONDO_GPT_MODE`, and builds the synthetic database. An unknown mode is rejected.
- **Sample requests:**
  - the five demo questions return the expected answers;
  - the chart and map are drawn from validated JSON by the page template;
  - the answer changes when the database changes;
  - the directions question calls the Maps stand-in with the building's coordinates from the database;
  - building lookup follows typos and partial addresses to SQLite, handles approval and unknown inputs, and asks for clarification on a shared street;
  - follow-up questions and "Clear Memory" work.
- **Live configuration:**
  - without settings, live mode stops before connecting to anything and names every missing variable;
  - partial or empty settings are reported by name, without their values;
  - with complete settings, the live agent is built (mocked in the test) and the page loads the Google Maps script.
- **Prompt and schema inspection** ([`test_prompt.py`](tests/test_prompt.py)):
  - neither the demo prompt nor the live prompt contains example rows. The live prompt is built as `create_live_agent` builds it, against a SQLite stand-in for PostgreSQL whose rows hold recognisable values. The table section of both prompts consists of `CREATE TABLE` statements only, and the live prompt describes exactly the tables in `main.LIVE_TABLES`;
  - `prefix.py` and `boilerplate.py` hold no table section or example rows;
  - the agent's `sql_db_schema` tool returns no rows, live mode connects with `sample_rows_in_table_info=0`, and `build_agent` refuses a database opened with LangChain's default.
- **Rendering:**
  - scripts, event handlers and unsafe links are removed from model text;
  - model HTML blocks are shown as code;
  - invalid charts and maps become error messages;
  - chart labels cannot close the page's script element;
  - map labels are escaped.
- **Imports:** the modules import without credentials.

All 43 tests passed with Python 3.11.15. The demo server was also checked over HTTP on 2026-12-11 with "What is the most recent sale?" and "Show a chart of sales volume by building".

## Live Mode

Live mode needs a PostgreSQL database that has the tables in `main.LIVE_TABLES` (`core_condobuilding`, `core_condomarket`, `core_condosale`, `core_condosale_buyers`, `core_condosale_sellers`, `core_condounit`, `core_condounit_current_owners` and `core_principal`) and these environment variables:

| Variable | Use |
| --- | --- |
| `OPENAI_API_KEY` | OpenAI chat model and embeddings |
| `PG_USER`, `PG_PASSWORD`, `PG_PORT`, `PG_DB` | PostgreSQL connection |
| `GPLACES_API_KEY` | Google Maps geocoding and directions |
| `FLASK_SECRET` | Flask session signing |

These are optional:

| Variable | Use |
| --- | --- |
| `PG_HOST` | PostgreSQL host. Default `localhost` |
| `OPENAI_MODEL` | Chat model. Default `gpt-4o-mini` |
| `GMAPS_API_KEY` | Key for the Google Maps script in the page. Default `GPLACES_API_KEY` |

Start live mode with `.venv/Scripts/flask.exe --app server run` or `.venv/Scripts/python server.py`. If a required variable is missing, the app stops with an error that names the missing variables.

At startup, live mode reads the `CREATE TABLE` statements of those tables from the database for the system prompt. If one of them is missing, building the agent fails with LangChain's `ValueError`.

### Not verified in live mode

The demo and tests do not check the live integrations. No test connects to PostgreSQL, OpenAI or Google Maps. These still need a run with real credentials:

- the connection to PostgreSQL, and reading the eight tables' schema from it, including PostgreSQL array columns;
- the SQL the real model writes, including PostgreSQL-specific syntax from the prompt. The live prompt used to include three example rows per table and now has none, so the model's answers have not been checked since that change;
- OpenAI chat and embedding calls with the pinned `openai` and `langchain-openai` versions;
- Google Maps geocoding and directions responses;
- whether the real model follows the JSON chart and map format;
- charts and maps rendered in a browser, including the Google Maps markers.

The system prompt asks the model to use a `google_places` tool to find schools, but that tool has never been registered with the agent.

## Data

All data in this repository is synthetic. [`demo/condo_demo.sql`](demo/condo_demo.sql) was written by hand, and the tests build their own small databases. The repository contains no data from the database the app was originally built for, and no database dump. `.gitignore` excludes `/sample_db.sql` so that a local dump is not committed by mistake.

In live mode, the system prompt and the `sql_db_schema` tool contain table definitions only, but the agent sends the results of its SQL queries to OpenAI, because the model writes its answers from them.

## Changes from the Original App

This repository starts from a reworked version of the original CondoGPT code:


- `server.py` builds the app with `create_app()` and checks the live settings before it connects to anything.
- `main.py` and `tools.py` no longer connect to PostgreSQL, OpenAI or Google Maps at import time. The live agent is built by `create_live_agent()` with the same prompt, model and tools as before.
- `tools.py` no longer creates a `GooglePlacesTool` at import. It was never added to the agent's tools, but it made importing the app fail without `GPLACES_API_KEY`.
- `requirements.txt` lists the packages the code imports, at the versions pinned before. The previous file was a full environment freeze. It could not be installed because it required `fitz==0.0.1.dev2`, which is no longer available, and it included packages the code does not use.
- The page loads the Google Maps script only when a key is configured, and shows a notice in demo mode.
- `prefix.py` holds only the shared rules. The rules now ask for chart and map JSON in place of HTML and JavaScript. The `marker_boilerplate` and map JavaScript examples in `boilerplate.py` are no longer used.
- The prompt's table section, which included example rows, is removed from `prefix.py`. Both modes read the table definitions from their database, without rows, through `connect_database`.
- The database dump and all data from the original database are left out. The demo and tests use synthetic data.
- The model's answers are rendered through `rendering.py` in place of being inserted into the page as HTML.

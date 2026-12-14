import os

from langchain_core.messages import SystemMessage, HumanMessage

from langgraph.prebuilt import create_react_agent

from prefix import SQL_INSTRUCTIONS
from boilerplate import holding_period_boilerplate, two_bed_holding_period_boilerplate
from rendering import answer_as_text, render_answer
from tools import setup_tools

# Environment variables that live mode needs. Values are never logged.
LIVE_ENV_VARS = ("OPENAI_API_KEY", "PG_USER", "PG_PASSWORD", "PG_PORT", "PG_DB", "GPLACES_API_KEY", "FLASK_SECRET")


def missing_live_settings(environ=None):
    """Return the names of the live-mode environment variables that are not set."""
    environ = os.environ if environ is None else environ
    return [name for name in LIVE_ENV_VARS if not environ.get(name)]


# The tables that the live prompt describes, as in the original prompt. Their CREATE TABLE
# statements are read from the database when the agent is built.
LIVE_TABLES = (
    "core_condobuilding",
    "core_condomarket",
    "core_condosale",
    "core_condosale_buyers",
    "core_condosale_sellers",
    "core_condounit",
    "core_condounit_current_owners",
    "core_principal",
)


def connect_database(uri, **engine_args):
    """Open ``uri`` for the agent with schema-only table info.

    LangChain's SQLDatabase adds three sample rows per table to its table info by
    default. That text goes into the system prompt and is returned by the agent's
    ``sql_db_schema`` tool, so both would send database rows to the model. With
    ``sample_rows_in_table_info=0`` they contain the CREATE TABLE statements only.
    """
    from langchain_community.utilities.sql_database import SQLDatabase

    return SQLDatabase.from_uri(uri, engine_args=engine_args or None, sample_rows_in_table_info=0)


def includes_sample_rows(db):
    """Whether ``db``'s table info would include sample rows (LangChain's default)."""
    return bool(getattr(db, "_sample_rows_in_table_info", 0))


def build_system_prompt(db, table_names=None):
    """The agent's rules followed by the schema of ``table_names`` (default: all tables).

    The table section is the CREATE TABLE statements read from ``db``, with no rows,
    in live and demo mode alike. Open ``db`` with ``connect_database``.
    """
    instructions = SQL_INSTRUCTIONS.format(
        table_names=db.get_usable_table_names(),
        holding_period_boilerplate = holding_period_boilerplate,
        two_bed_holding_period_boilerplate = two_bed_holding_period_boilerplate,
    )
    tables = db.get_table_info(list(table_names) if table_names else None)
    return instructions + "Only use the following tables:\n\n" + tables + "\n"


def build_agent(db, llm, embeddings=None, maps_client=None, table_names=None, *, local_building_lookup=False):
    """Create the SQL agent for ``db`` with shared rules and a configurable building lookup."""
    if includes_sample_rows(db):
        raise ValueError("Open the database with connect_database() so table info has no sample rows.")
    system_message = SystemMessage(content=build_system_prompt(db, table_names))

    tools = setup_tools(db, llm, embeddings=embeddings, maps_client=maps_client,
                        local_building_lookup=local_building_lookup)

    return create_react_agent(llm, tools, messages_modifier=system_message)


def create_live_agent():
    """Connect to PostgreSQL and OpenAI using the PG_*, OPENAI_API_KEY and GPLACES_API_KEY settings."""
    from langchain_openai import ChatOpenAI

    POSTGRES_USER = os.getenv("PG_USER")
    POSTGRES_PASSWORD = os.getenv("PG_PASSWORD")
    POSTGRES_HOST = os.getenv("PG_HOST", "localhost")
    POSTGRES_PORT = os.getenv("PG_PORT")
    POSTGRES_DB = os.getenv("PG_DB")

    connection_string = f"postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{POSTGRES_HOST}:{POSTGRES_PORT}/{POSTGRES_DB}"

    db = connect_database(connection_string)

    llm = ChatOpenAI(model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))

    return build_agent(db, llm, table_names=LIVE_TABLES)

def print_sql(sql):
    print("""
    The SQL query is:

          {}

    """.format(sql))

def process_question(prompted_question, conversation_history, agent_executor):
    """Ask the agent and return the answer as items for the template (see rendering.py)."""
    context = "\n".join(
        [f"Q: {entry['question']}\n A: {answer_as_text(entry['answer'])}"
         for entry in conversation_history]
    )
    consolidated_prompt = f"""
    Previous conversation:
    {context}

    New question: {prompted_question}
    Please answer the new question, taking into account the context from the previous conversation if relevant.
    """
    prompt = consolidated_prompt if conversation_history else prompted_question

    content = []

    for s in agent_executor.stream({"messages": HumanMessage(content=prompt)}):
        for msg in s.get("agent", {}).get ("messages", []):
            for call in msg.tool_calls:
                if sql := call.get("args", {}).get("query", None):
                    print_sql(sql)
            print(msg.content)
            content.extend(render_answer(msg.content))

    return content

# process_question("What is the most recent sale in the database") # for testing openai api

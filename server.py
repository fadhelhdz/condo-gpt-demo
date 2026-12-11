import os
from pathlib import Path
from uuid import uuid4
from flask import Flask, render_template, request, session
from main import process_question, missing_live_settings

MAX_CONTENT_LENGTH = 3

MODES = ("live", "demo")


class ConfigurationError(RuntimeError):
    """Raised when the app is started without the settings its mode needs."""


def get_conversation_history():
    if "conversation_history" not in session:
        session["conversation_history"] = []
    return session["conversation_history"]

def add_to_conversation_history(question, answer):
    history = get_conversation_history()
    history.append({"question": question, "answer": answer})
    if len(history) > MAX_CONTENT_LENGTH:
        history.pop(0)
    session["conversation_history"] = history


def create_app(mode=None, environ=None, demo_db_path=None, agent=None):
    """Create the Flask app.

    The mode comes from ``mode`` or the CONDO_GPT_MODE environment variable:
    ``live`` (default) uses PostgreSQL, OpenAI and Google Maps and needs the
    settings in ``main.LIVE_ENV_VARS``; ``demo`` uses a synthetic SQLite
    database and offline stand-ins, and needs no credentials.
    """
    environ = os.environ if environ is None else environ
    mode = (mode or environ.get("CONDO_GPT_MODE") or "live").lower()
    if mode not in MODES:
        raise ConfigurationError(f"CONDO_GPT_MODE must be one of {', '.join(MODES)}, not {mode!r}")

    app = Flask(__name__)
    app.config["CONDO_GPT_MODE"] = mode

    if mode == "live":
        missing = missing_live_settings(environ)
        if missing:
            raise ConfigurationError(
                "Live mode needs these environment variables: " + ", ".join(missing)
                + ". Set them, or start the offline demo with CONDO_GPT_MODE=demo."
            )
        app.secret_key = environ["FLASK_SECRET"]
        gmaps_api_key = environ.get("GMAPS_API_KEY") or environ.get("GPLACES_API_KEY")
        if agent is None:
            from main import create_live_agent

            agent = create_live_agent()
    else:
        app.secret_key = environ.get("FLASK_SECRET") or "condo-gpt-offline-demo"
        gmaps_api_key = None  # The demo page loads no Google Maps script.
        if agent is None:
            from demo import create_demo_agent

            demo_db_path = demo_db_path or environ.get("CONDO_GPT_DEMO_DB") or str(Path(app.instance_path) / "condo_demo.sqlite")
            agent = create_demo_agent(demo_db_path)

    def render(result):
        return render_template("index.html", result=result, gmaps_api_key=gmaps_api_key, demo_mode=mode == "demo")

    @app.route("/", methods=["GET", "POST"])
    def index():
        result = None

        if "user_id" not in session:
            session["user_id"] = str(uuid4())

        if request.method == "POST":
            if request.form.get("sign_out", None):
                session.clear()
                return render(result)
            question = request.form["question"]
            conversation_history = get_conversation_history()
            result = process_question(question, conversation_history, agent)
            add_to_conversation_history(question, result)
        return render(result)

    return app


if __name__ == "__main__":
    try:
        app = create_app()
    except ConfigurationError as error:
        raise SystemExit(f"error: {error}")
    app.run(debug=True)

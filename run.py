"""Local development server runner."""

from __future__ import annotations

import os

from dotenv import load_dotenv

from app import create_app

load_dotenv()

app = create_app(os.environ.get("APP_ENV", "development"))

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(host=host, port=port, debug=debug)

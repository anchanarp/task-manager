"""Production WSGI entry point (e.g. `gunicorn wsgi:app`)."""

from __future__ import annotations

import os

from dotenv import load_dotenv

from app import create_app

load_dotenv()

app = create_app(os.environ.get("APP_ENV", "production"))

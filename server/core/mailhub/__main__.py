from aiohttp import web

from .main import make_app
import os

web.run_app(make_app(), host="0.0.0.0", port=int(os.environ.get("MAILHUB_PORT", "8080")), access_log=None)

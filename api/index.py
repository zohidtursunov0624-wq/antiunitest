import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(ROOT_DIR, "backend")
for _p in (ROOT_DIR, BACKEND_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Explicit package imports so @vercel/python static AST bundler traces every module
import backend.ai_explain  # noqa: F401
import backend.database  # noqa: F401
import backend.parser  # noqa: F401
import backend.payments  # noqa: F401
import backend.seed_data  # noqa: F401
import backend.telegram_bot  # noqa: F401
import backend.topic_engine  # noqa: F401
from backend.api_core import PlatformRequestHandler


class handler(PlatformRequestHandler):
    """Vercel Serverless Python entrypoint."""
    pass

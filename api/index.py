import os
import sys

# Ensure backend directory is importable inside Vercel Python Serverless runtime
BACKEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from api_core import PlatformRequestHandler


class handler(PlatformRequestHandler):
    """Vercel Serverless Python entrypoint."""
    pass

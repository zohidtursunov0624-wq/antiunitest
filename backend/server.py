import os
import sys
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from api_core import PlatformRequestHandler
from database import ensure_db_ready
from seed_data import seed_initial_public_deck


def run_server(host: str = "0.0.0.0", port: int = 8000) -> None:
    ensure_db_ready()
    seed_initial_public_deck()
    srv = ThreadingHTTPServer((host, port), PlatformRequestHandler)
    print("=" * 64)
    print("  AntiUniTest Platformasi ishga tushdi!")
    print(f"  Manzil:       http://localhost:{port}")
    print("  Admin login:  admin")
    print("  Admin parol:  admin123")
    print("=" * 64)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nServer to'xtatildi.")
        srv.server_close()


if __name__ == "__main__":
    port_env = int(os.environ.get("PORT", "8000"))
    run_server(port=port_env)

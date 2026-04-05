"""
BS Algo Trader — Main Entry Point
Starts the FastAPI server and opens the dashboard in the system browser.
"""
import argparse
import os
import sys
import socket
import signal
import logging
import webbrowser
import threading
import time
from pathlib import Path
from datetime import datetime

import uvicorn


def get_base_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# Ensure the project root is on sys.path
_base = get_base_dir()
if _base not in sys.path:
    sys.path.insert(0, _base)


def find_free_port(start: int = 5000, max_tries: int = 100) -> int:
    for port in range(start, start + max_tries):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("0.0.0.0", port))
                return port
        except OSError:
            continue
    raise RuntimeError(f"No free port found in range {start}-{start + max_tries}")


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def setup_logging(base_dir: str):
    log_dir = os.path.join(base_dir, "data", "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, f"bs_algo_{datetime.now().strftime('%Y-%m-%d')}.log")

    # Clean old logs (>30 days)
    try:
        for f in Path(log_dir).glob("bs_algo_*.log"):
            if (datetime.now() - datetime.fromtimestamp(f.stat().st_mtime)).days > 30:
                f.unlink()
    except Exception:
        pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def main():
    parser = argparse.ArgumentParser(description="BS Algo Trader")
    parser.add_argument("--scheduled", action="store_true",
                        help="Launched by Task Scheduler — headless mode, no browser")
    args = parser.parse_args()

    base_dir = get_base_dir()

    os.makedirs(os.path.join(base_dir, "config"), exist_ok=True)
    os.makedirs(os.path.join(base_dir, "data"), exist_ok=True)
    os.makedirs(os.path.join(base_dir, "data", "logs"), exist_ok=True)

    setup_logging(base_dir)
    logger = logging.getLogger("bs_algo")

    os.environ["BS_ALGO_BASE_DIR"] = base_dir

    try:
        port = find_free_port(5000)
    except RuntimeError:
        port = 5000

    local_ip = get_local_ip()
    local_url = f"http://localhost:{port}"
    network_url = f"http://{local_ip}:{port}"

    logger.info(f"Starting BS Algo Trader on port {port}")
    print(f"\n{'='*50}")
    print(f"  BS Algo Trader")
    print(f"  Local:    {local_url}")
    print(f"  Network:  {network_url}")
    print(f"  Press Ctrl+C to stop")
    print(f"{'='*50}\n")

    def shutdown(signum, frame):
        logger.info("Shutting down...")
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    config = uvicorn.Config(
        "bs_algo.web.app:app",
        host="0.0.0.0",
        port=port,
        log_level="warning",
        reload=False,
    )
    server = uvicorn.Server(config)

    import bs_algo.web.app as web_app
    web_app.uvicorn_server = server
    web_app.is_scheduled = args.scheduled

    if args.scheduled:
        server.run()
        return

    # Open browser automatically after server starts
    def open_browser():
        time.sleep(1.5)
        webbrowser.open(local_url)

    threading.Thread(target=open_browser, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()

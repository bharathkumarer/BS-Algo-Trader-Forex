"""
BS Algo Trader — Main Entry Point
Starts the FastAPI server and opens the dashboard in a native app window (pywebview).
Falls back to the system browser if pywebview is not installed.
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
# This is a demo

def get_base_dir() -> str:
    """Get the base directory (works for both dev and PyInstaller)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# Ensure the project root is on sys.path so uvicorn can import bs_algo
_base = get_base_dir()
if _base not in sys.path:
    sys.path.insert(0, _base)


def find_free_port(start: int = 5000, max_tries: int = 100) -> int:
    """Find a free port starting from the given port."""
    for port in range(start, start + max_tries):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return port
        except OSError:
            continue
    raise RuntimeError(f"No free port found in range {start}-{start + max_tries}")


def setup_logging(base_dir: str):
    """Configure logging to file and console."""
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
                        help="Launched by Task Scheduler — enables auto-stop, suppresses browser")
    args = parser.parse_args()

    base_dir = get_base_dir()

    # Ensure directories exist
    os.makedirs(os.path.join(base_dir, "config"), exist_ok=True)
    os.makedirs(os.path.join(base_dir, "data"), exist_ok=True)
    os.makedirs(os.path.join(base_dir, "data", "logs"), exist_ok=True)

    setup_logging(base_dir)
    logger = logging.getLogger("bs_algo")

    # Set base_dir as environment variable for the web app
    os.environ["BS_ALGO_BASE_DIR"] = base_dir

    # Find a free port
    try:
        port = find_free_port(5000)
    except RuntimeError:
        port = 5000

    url = f"http://localhost:{port}"
    logger.info(f"Starting BS Algo Trader on {url}")
    print(f"\n{'='*50}")
    print(f"  BS Algo Trader")
    print(f"  Dashboard: {url}")
    print(f"  Press Ctrl+C to stop")
    print(f"{'='*50}\n")

    # Handle graceful shutdown
    def shutdown(signum, frame):
        logger.info("Shutting down...")
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    # Run server (using Server instance for programmatic shutdown support)
    config = uvicorn.Config(
        "bs_algo.web.app:app",
        host="127.0.0.1",
        port=port,
        log_level="warning",
        reload=False,
    )
    server = uvicorn.Server(config)

    # Store server reference and scheduled flag so signal_manager can trigger shutdown
    import bs_algo.web.app as web_app
    web_app.uvicorn_server = server
    web_app.is_scheduled = args.scheduled

    if args.scheduled:
        # Headless mode — just run the server, no window
        server.run()
        return

    # Check if pywebview is available
    try:
        import webview
        _use_webview = True
    except ImportError:
        _use_webview = False
        logger.warning("pywebview not installed — falling back to browser. Run: pip install pywebview")

    if _use_webview:
        # pywebview must own the main thread; run uvicorn in background
        server_thread = threading.Thread(target=server.run, daemon=True)
        server_thread.start()
        time.sleep(1.5)  # wait for server to be ready

        window = webview.create_window(
            "BS Algo Trader",
            url,
            width=1440,
            height=900,
            min_size=(1024, 700),
        )
        webview.start()
    else:
        # Browser fallback
        def open_browser():
            time.sleep(1.5)
            webbrowser.open(url)
        threading.Thread(target=open_browser, daemon=True).start()
        server.run()


if __name__ == "__main__":
    main()

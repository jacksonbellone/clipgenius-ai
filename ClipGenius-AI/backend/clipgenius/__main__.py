"""Start the ClipGenius AI server:  python -m clipgenius [--port 8765] [--no-browser]"""
import argparse
import logging
import threading
import time
import webbrowser


def main():
    ap = argparse.ArgumentParser(description="ClipGenius AI local server")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser window")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    import uvicorn
    from .app import app

    url = f"http://127.0.0.1:{args.port}"
    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(1.5), webbrowser.open(url)), daemon=True).start()
    print(f"\n  ClipGenius AI is running at {url}\n  Press Ctrl+C to stop.\n")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

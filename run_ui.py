"""Launcher for the Daily Briefing local management Web UI."""

import argparse
from web.server import start_server


def main() -> None:
    parser = argparse.ArgumentParser(description="InfoAutoCollector Web UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    start_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()

"""Run the RoadSense website for real use, with Waitress (a production web server) instead of "flask run", which is
meant for development only.

    python serve.py                 this laptop only (http://localhost:5000), and behind an HTTPS tunnel
    python serve.py --lan           also other devices on the campus network (http://<this laptop's address>:5000)
    python serve.py --port 8080     another port

Needs: pip install waitress. To start it with Windows, run install_autostart.bat (one folder up) as administrator."""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def main():
    ap = argparse.ArgumentParser(description="RoadSense website (production server)")
    ap.add_argument("--lan", action="store_true", help="let other devices on the network open it")
    ap.add_argument("--port", type=int, default=int(os.environ.get("ROADSENSE_PORT", "5000")))
    ap.add_argument("--threads", type=int, default=32)
    args = ap.parse_args()
    os.chdir(HERE)
    try:
        from waitress import serve
    except ImportError:
        sys.exit("Install the production server first:  python -m pip install waitress")
    from roadsense import create_app
    app = create_app()
    # live notifications on open pages keep one connection each: most threads stay free for pages, the rest of
    # the open pages ask every few seconds instead (alerts.py)
    app.config["STREAM_ROOM"] = max(2, args.threads - 12)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    print(f"RoadSense website on http://{'<this laptop>' if args.lan else 'localhost'}:{args.port}  (Ctrl+C stops it)")
    opts = dict(threads=args.threads, channel_timeout=180, ident="RoadSense")
    if args.lan:
        serve(app, host=host, port=args.port, **opts)
    else:
        # localhost can mean 127.0.0.1 or ::1 to a browser: answer on both, so it never waits for the wrong one
        try:
            serve(app, listen=f"127.0.0.1:{args.port} [::1]:{args.port}", **opts)
        except OSError:
            serve(app, host=host, port=args.port, **opts)


if __name__ == "__main__":
    main()

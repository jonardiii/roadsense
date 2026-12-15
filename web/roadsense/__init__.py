"""RoadSense web system: admin and driver portal plus the detector API."""
import os
import secrets

from flask import Flask, render_template

from . import db, utils


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)

    secret = os.environ.get("ROADSENSE_SECRET")
    if not secret:
        key_file = os.path.join(app.instance_path, "secret_key")
        if not os.path.exists(key_file):
            with open(key_file, "w") as fh:
                fh.write(secrets.token_hex(32))
        with open(key_file) as fh:
            secret = fh.read().strip()

    app.config.update(
        SECRET_KEY=secret,
        DATABASE=os.path.join(app.instance_path, "roadsense.db"),
        EVIDENCE_DIR=os.path.join(app.instance_path, "evidence"),
        MAX_CONTENT_LENGTH=100 * 1024 * 1024,  # a photo plus a short video clip at the camera's full 2K size
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)
    os.makedirs(app.config["EVIDENCE_DIR"], exist_ok=True)

    if os.environ.get("ROADSENSE_PROXY") == "1":
        # Behind Cloudflare Tunnel: visitors use https://<your address>, but the tunnel reaches this laptop over plain
        # http. Trust the tunnel's X-Forwarded-* headers, so the addresses the site builds (Google sign-in's return
        # address, links in emails) start with https and the public name, not http://localhost.
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)

    from . import admin, alerts, api, auth, cli, undo, user

    with app.app_context():
        undo.clean_start()          # deletes from before a restart can no longer be undone
    app.register_blueprint(auth.bp)
    app.register_blueprint(undo.bp)
    app.register_blueprint(alerts.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(user.bp)
    app.register_blueprint(api.bp)

    @app.route("/sw.js")
    def service_worker():
        """The notification worker (static/sw.js), served from the top of the site so its notifications can open any
        page. It only shows notifications and opens the page they point to: it never handles page loads."""
        from flask import send_from_directory
        resp = send_from_directory(app.static_folder, "sw.js", mimetype="text/javascript", max_age=0)
        resp.headers["Cache-Control"] = "no-cache"
        resp.headers["Service-Worker-Allowed"] = "/"
        return resp
    cli.register(app)
    if app.config.get("SMS_RETRY_SECONDS", 60) and not app.config.get("TESTING"):
        from . import sms
        sms.start_retry_thread(app, app.config.get("SMS_RETRY_SECONDS", 60))

    app.before_request(utils.one_address)       # one address, so Google's sign-in always gets the same one
    app.before_request(utils.load_user)
    app.before_request(utils.csrf_protect)
    app.context_processor(utils.inject_globals)
    app.context_processor(lambda: {"undo_toast": undo.toast(), "undo_seconds": undo.SECONDS,
                                   "alerts_last": alerts.last_id})
    from . import captcha
    app.context_processor(lambda: {"turnstile_site_key": captcha.site_key})
    app.add_template_filter(utils.fmt_dt, "dt")
    app.add_template_filter(utils.fmt_day, "day")
    app.add_template_filter(utils.fmt_when, "when")
    app.add_template_filter(utils.label, "label")
    app.add_template_global(utils.also, "also")
    app.add_template_global(utils.kind, "kind")
    from . import media
    app.add_template_global(media.clip_wide, "clip_wide")   # both cameras side by side: the clip goes across the page
    app.add_template_filter(utils.sounds, "sounds")
    app.add_template_filter(utils.format_plate, "plate")
    app.add_template_filter(utils.next_step, "next_step")

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def _error(err):
        titles = {
            400: "That request didn't work",
            403: "You don't have access to this page",
            404: "Page not found",
            413: "That file is too large",
        }
        return (
            render_template(
                "error.html", code=err.code, title=titles.get(err.code, "Error"),
                detail=getattr(err, "description", ""),
            ),
            err.code,
        )

    # ---- speed: files the browser keeps, and smaller pages ----
    # Every stylesheet and script link carries its file's last-changed time (?v=...), so a changed file always has a
    # new address. The browser can then keep each one for a year without asking again (no round trip per file on every
    # page), and still gets an edited file at once.
    @app.url_defaults
    def _static_version(endpoint, values):
        if endpoint == "static" and values.get("filename"):
            try:
                values["v"] = str(int(os.stat(os.path.join(app.static_folder, values["filename"])).st_mtime))
            except (OSError, ValueError):
                pass

    import gzip
    from flask import request
    packed = {}           # static file -> (its last-changed time, gzipped bytes), so each is compressed once
    TEXT = ("text/html", "text/css", "text/javascript", "application/javascript", "application/json",
            "text/csv", "image/svg+xml", "text/plain")

    def _compress(resp):
        """Pages, styles and scripts sent gzipped to browsers that accept it (most of them are text: about a fifth
        of the size over the campus Wi-Fi). Never a live stream, a video, a partial or an unchanged (304) reply."""
        if (resp.status_code != 200 or "Content-Encoding" in resp.headers
                or (resp.is_streamed and request.endpoint != "static")     # a file is sent as a stream too; a live feed is one
                or resp.mimetype not in TEXT or "gzip" not in request.headers.get("Accept-Encoding", "")
                or request.headers.get("Range")):
            return resp
        key = None
        if request.endpoint == "static":
            path = os.path.join(app.static_folder, (request.view_args or {}).get("filename", ""))
            try:
                key = (path, os.stat(path).st_mtime)
            except OSError:
                key = None
            body = packed[key[0]][1] if key and key[0] in packed and packed[key[0]][0] == key[1] else None
        else:
            body = None
        resp.direct_passthrough = False
        if body is not None and hasattr(resp.response, "close"):
            resp.response.close()                  # the file itself is not needed: its packed copy is ready
        if body is None:
            raw = resp.get_data()
            if len(raw) < 1024:
                return resp
            body = gzip.compress(raw, 6)
            if key:
                packed[key[0]] = (key[1], body)
        resp.set_data(body)
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers.pop("ETag", None)            # the packed copy is a different set of bytes
        resp.vary.add("Accept-Encoding")
        return resp

    @app.after_request
    def _headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        # pages of a signed-in person are never kept by the browser: after Log out on a shared computer (the guard
        # office), Back must not bring a driver's or the office's page back from the cache
        from flask import g
        if getattr(g, "user", None) is not None and resp.mimetype == "text/html":
            resp.headers["Cache-Control"] = "no-store"
        if request.endpoint == "static" and request.args.get("v") and resp.status_code in (200, 304):
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"   # its address changes with it
        return _compress(resp)

    return app

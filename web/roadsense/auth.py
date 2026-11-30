"""Landing page, sign up, log in, Google sign-in, log out and password reset by a code sent to the phone and email."""
import secrets
import json
import time

from flask import (Blueprint, current_app, flash, g, jsonify, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from . import captcha, db, faceid, google, mailer, sms, utils

bp = Blueprint("auth", __name__)

MAX_FAILS = 5
WINDOW_SECONDS = 300
RESET_MINUTES = 10       # a code is valid this long
RESET_TRIES = 5          # wrong codes allowed before a new code must be requested
RESEND_SECONDS = 60      # a new code is not sent again within this time


def _failures():
    """Failed log-in attempts per (ip, email): [count, first_attempt_time]. Kept per app."""
    return current_app.extensions.setdefault("login_failures", {})


def _locked(key):
    entry = _failures().get(key)
    if not entry:
        return False
    if time.time() - entry[1] > WINDOW_SECONDS:
        _failures().pop(key, None)
        return False
    return entry[0] >= MAX_FAILS


@bp.context_processor
def _auth_page_extras():
    return {"google_enabled": google.enabled(),
            "no_admin": db.get_db().execute("SELECT 1 FROM users WHERE role = 'admin'").fetchone() is None}


# ---------- the first administrator, made from the website ----------
SETUP_MINUTES = 10       # the setup code is valid this long
SETUP_TRIES = 5          # wrong codes allowed before starting again


def _admin_exists():
    return db.get_db().execute("SELECT 1 FROM users WHERE role = 'admin'").fetchone() is not None


def _mask_email(email):
    name, _, domain = email.partition("@")
    return f"{name[:2]}{'*' * max(len(name) - 2, 1)}@{domain}"


def _send_setup_code(p):
    """Send a fresh code to the email and the phone the person typed. Returns the text for the page, saying where it went.
    If neither can be sent yet (email and SMS are set up in Settings, which needs an administrator), the code is written
    to the server's log, so a brand new install can never be locked out of its own first setup."""
    code = f"{secrets.randbelow(10 ** 6):06d}"
    p["code_hash"] = generate_password_hash(code)
    now = time.time()
    p["sent_at"], p["expires"], p["attempts"] = now, now + SETUP_MINUTES * 60, 0
    where = []
    if mailer.enabled() and mailer.send_code(p["email"], code, purpose="setup") == "sent":
        where.append(f"your email {_mask_email(p['email'])}")
    if p["phone"] and sms.send_code(p["phone"], code, purpose="setup") == "sent":
        where.append(f"your phone ending {p['phone'][-4:]}")
    if where:
        return "A 6-digit code was sent to " + " and ".join(where) + "."
    current_app.logger.warning("RoadSense first-time setup code (email and SMS are not set up yet): %s", code)
    return ("Email and SMS are not set up yet, so the code could not be sent to you. It is shown in the window where "
            "RoadSense is running (the server's log). Ask whoever runs the server, or set up Gmail and SMS first.")


@bp.route("/setup", methods=["GET", "POST"])
def setup():
    """Create the first administrator. Only works while there is none. The email (and phone) you type must prove
    they are yours: a 6-digit code is sent there, and the account is made only after you enter it."""
    if _admin_exists():
        return redirect(url_for("auth.login"))
    store = current_app.extensions.setdefault("pending_setup", {})
    now = time.time()
    for token in [t for t, p in store.items() if p["expires"] < now]:
        store.pop(token, None)
    pending = store.get(session.get("setup_token"))
    form = {}
    if request.method == "POST":
        action = request.form.get("action", "start")
        key = (request.remote_addr, "setup")
        if _locked(key):
            flash("Too many attempts. Try again in a few minutes.", "error")
            return render_template("setup.html", form=form, pending=pending), 429
        if action == "cancel":
            store.pop(session.pop("setup_token", None), None)
            return redirect(url_for("auth.setup"))
        if pending and action == "resend":
            if now - pending["sent_at"] < RESEND_SECONDS:
                flash("A code was just sent. Wait a minute to request another.", "error")
            else:
                flash(_send_setup_code(pending), "ok")
            return redirect(url_for("auth.setup"))
        if pending and action == "verify":
            code = request.form.get("code", "").strip()
            if pending["attempts"] >= SETUP_TRIES or not check_password_hash(pending["code_hash"], code):
                pending["attempts"] += 1
                entry = _failures().setdefault(key, [0, time.time()])
                entry[0] += 1
                if pending["attempts"] >= SETUP_TRIES:
                    store.pop(session.pop("setup_token", None), None)
                    flash("Too many incorrect codes. Start again to get a new one.", "error")
                    return redirect(url_for("auth.setup"))
                flash("Incorrect code.", "error")
                return render_template("setup.html", form=form, pending=pending), 400
            conn = db.get_db()
            if conn.execute("SELECT 1 FROM users WHERE email = ?", (pending["email"],)).fetchone():
                store.pop(session.pop("setup_token", None), None)
                flash("An account with this email already exists.", "error")
                return redirect(url_for("auth.setup"))
            cur = conn.execute("INSERT INTO users(full_name, email, phone, password_hash, role, created_at) "
                               "VALUES (?, ?, ?, ?, 'admin', ?)",
                               (pending["full_name"], pending["email"], pending["phone"], pending["password_hash"],
                                utils.now_str()))
            conn.commit()
            _failures().pop(key, None)
            store.pop(session.get("setup_token"), None)
            session.clear()
            session["uid"] = cur.lastrowid
            session["launch"] = True             # the first page opens like an app launching
            flash("Administrator created. Next, open Settings to set up the camera feed, SMS, email and Google sign-in.", "ok")
            return redirect(url_for("admin.dashboard"))
        if action in ("verify", "resend"):                 # no setup in progress in this browser (or the code expired)
            flash("Start again: enter your details to get a new code.", "error")
            return redirect(url_for("auth.setup"))
        # action == "start": check the details and send the code
        form = {k: request.form.get(k, "").strip() for k in ("full_name", "email", "phone")}
        password, confirm = request.form.get("password", ""), request.form.get("confirm", "")
        phone = utils.normalize_phone(form["phone"]) if form["phone"] else None
        errors = []
        if not 2 <= len(form["full_name"]) <= 80:
            errors.append("Enter your full name.")
        if not utils.EMAIL_RE.match(form["email"]) or len(form["email"]) > 120:
            errors.append("Enter a valid email address.")
        if form["phone"] and not phone:
            errors.append("Enter a Philippine mobile number like 09171234567, or leave it empty.")
        if len(password) < 8 or password != confirm:
            errors.append("Use a password of at least 8 characters, entered twice the same.")
        if not errors and db.get_db().execute("SELECT 1 FROM users WHERE email = ?", (form["email"].lower(),)).fetchone():
            errors.append("An account with this email already exists.")
        sent = current_app.extensions.setdefault("setup_sent", {})
        if not errors and now - sent.get(request.remote_addr, 0) < RESEND_SECONDS:
            errors.append("A code was just sent. Wait a minute before trying again.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            return render_template("setup.html", form=form, pending=None), 400
        sent[request.remote_addr] = now
        store.pop(session.get("setup_token"), None)
        pending = {"full_name": form["full_name"], "email": form["email"].lower(), "phone": phone,
                   "password_hash": generate_password_hash(password), "masked": _mask_email(form["email"].lower())}
        flash(_send_setup_code(pending), "ok")
        token = secrets.token_urlsafe(16)
        store[token] = pending
        session["setup_token"] = token
        return redirect(url_for("auth.setup"))
    return render_template("setup.html", form=form, pending=pending)


@bp.route("/")
def landing():
    if g.user:
        return redirect(utils.home_for(g.user))
    return render_template("landing.html")


# ---------- Face ID: signing in with the laptop camera (faceid.py; face.js on the page) ----------
@bp.route("/login/face", methods=["POST"])
def face_login():
    """The browser sends the face prints of what its camera sees. Recognised: signed in as with the password
    (two-step sign-in, if it is on, still asks for its code). Not yet: keep looking. Refused: use the password."""
    user, why = faceid.match(faceid.parse(request.form.get("prints", "")))
    if user is None:
        return jsonify(ok=False, keep=not why, error=why or ""), (200 if not why else 403)
    session.clear()
    resp = _signed_in(user)
    return jsonify(ok=True, next=resp.location)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(utils.home_for(g.user))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        key = (request.remote_addr, email)
        if _locked(key):
            flash("Too many attempts. Try again in a few minutes.", "error")
            return render_template("login.html", email=email, captcha=_login_captcha()), 429
        if _login_captcha():
            passed, why = captcha.verify(request.form.get("cf-turnstile-response"), request.remote_addr)
            if not passed:
                flash(why, "error")
                return render_template("login.html", email=email, captcha=True), 400
        row = db.get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if row and row["active"] and check_password_hash(row["password_hash"], password):
            _failures().pop(key, None)
            session.clear()
            return _signed_in(row)
        entry = _failures().setdefault(key, [0, time.time()])
        entry[0] += 1
        flash("Incorrect email or password.", "error")
        return render_template("login.html", email=email, captcha=_login_captcha()), 401
    return render_template("login.html", email="", captcha=_login_captcha())


def _signed_in(row):
    """The password (or Google) was right. With two-step sign-in on (anyone: administrator or driver), the code from
    the authenticator app comes next (totp.py); otherwise straight in. Call after session.clear()."""
    if row["totp_secret"]:
        session["two_step"] = {"uid": row["id"], "t": time.time(), "tries": 0}
        return redirect(url_for("auth.login_code"))
    session["uid"] = row["id"]
    session["launch"] = True             # the first page opens like an app launching
    return redirect(utils.home_for(row))


def _login_captcha():
    """Log in asks for the "I am human" check once this address has typed a wrong password a few times."""
    if not captcha.enabled():
        return False
    ip, now = request.remote_addr, time.time()
    wrong = sum(n for (addr, _e), (n, t) in _failures().items() if addr == ip and now - t <= WINDOW_SECONDS)
    return wrong >= captcha.LOGIN_AFTER


@bp.route("/login/code", methods=["GET", "POST"])
def login_code():
    """The second step for anyone with two-step sign-in: the 6-digit code from their authenticator app, or
    one of their backup codes. Five tries and five minutes, then back to the password."""
    from . import totp
    pend = session.get("two_step")
    if not pend or time.time() - pend.get("t", 0) > 300 or pend.get("tries", 0) >= 5:
        session.pop("two_step", None)
        flash("The code expired. Sign in again." if pend else "Sign in first.", "error")
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        conn = db.get_db()
        row = conn.execute("SELECT * FROM users WHERE id = ? AND active = 1", (pend["uid"],)).fetchone()
        code = request.form.get("code", "")
        ok = False
        if row and row["totp_secret"]:
            step = totp.check(row["totp_secret"], code, row["totp_last"] or 0)
            if step:
                conn.execute("UPDATE users SET totp_last = ? WHERE id = ?", (step, row["id"]))
                ok = True
            else:
                used, left = totp.use_backup_code(row["totp_backup"], code)
                if used:
                    conn.execute("UPDATE users SET totp_backup = ? WHERE id = ?", (left, row["id"]))
                    ok = True
                    flash(f"Backup code used. {len(json.loads(left))} left: make new ones on your account page if few are left.",
                          "ok")
            conn.commit()
        if ok:
            session.clear()
            session["uid"] = row["id"]
            session["launch"] = True
            return redirect(utils.home_for(row))
        pend["tries"] = pend.get("tries", 0) + 1
        session["two_step"] = pend
        flash("Incorrect code. Enter the latest code from your authenticator app.", "error")
        return render_template("login_code.html"), 401
    return render_template("login_code.html")


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if g.user:
        return redirect(utils.home_for(g.user))
    form = {}
    if request.method == "POST":
        form = {k: request.form.get(k, "").strip() for k in
                ("full_name", "email", "phone", "gate_pass_no", "plate", "vehicle_type")}
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        errors = []

        if not 2 <= len(form["full_name"]) <= 80:
            errors.append("Enter your full name.")
        if not utils.EMAIL_RE.match(form["email"]) or len(form["email"]) > 120:
            errors.append("Enter a valid email address.")
        phone = utils.normalize_phone(form["phone"])
        if not phone:
            errors.append("Enter a Philippine mobile number, like 09171234567. SMS alerts go here.")
        if len(password) < 8:
            errors.append("Use a password with at least 8 characters.")
        if password != confirm:
            errors.append("The two passwords don't match.")
        if len(form["gate_pass_no"]) > 30:
            errors.append("The gate pass number is too long.")

        plate = utils.normalize_plate(form["plate"])
        if plate and not utils.valid_plate(plate):
            errors.append("Enter a valid plate number, like ABC 1234.")
        vtype = form["vehicle_type"] if form["vehicle_type"] in ("car", "motorcycle", "other") else "car"

        conn = db.get_db()
        if not errors:
            if conn.execute("SELECT 1 FROM users WHERE email = ?", (form["email"],)).fetchone():
                errors.append("An account with this email already exists. Try logging in.")
            if plate and conn.execute("SELECT 1 FROM vehicles WHERE plate = ?", (plate,)).fetchone():
                errors.append("This plate is already registered. Ask the Security Services office if it's yours.")

        if not errors:
            passed, why = captcha.verify(request.form.get("cf-turnstile-response"), request.remote_addr)
            if not passed:
                errors.append(why)
        if errors:
            for msg in errors:
                flash(msg, "error")
            return render_template("signup.html", form=form), 400

        now = utils.now_str()
        cur = conn.execute(
            "INSERT INTO users(full_name, email, phone, gate_pass_no, password_hash, role, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'user', ?)",
            (form["full_name"], form["email"].lower(), phone, form["gate_pass_no"] or None,
             generate_password_hash(password), now),
        )
        if plate:
            conn.execute(
                "INSERT INTO vehicles(user_id, plate, vehicle_type, verified, created_at) "
                "VALUES (?, ?, ?, 0, ?)", (cur.lastrowid, plate, vtype, now))
        conn.commit()
        session.clear()
        session["uid"] = cur.lastrowid
        session["launch"] = True             # the first page opens like an app launching
        flash("Account created. Violations are linked to you once the Security Services "
              "office verifies your plate.", "ok")
        return redirect(url_for("user.dashboard"))
    return render_template("signup.html", form=form)


# ---------- Sign in with Google ----------
def _google_fail(message):
    flash(message, "error")
    return redirect(url_for("auth.login"))


@bp.route("/auth/google")
def google_start():
    if g.user:
        return redirect(utils.home_for(g.user))
    if not google.enabled():
        return _google_fail("Sign in with Google is not set up yet. Ask the Security Services office.")
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    session["g_state"], session["g_nonce"] = state, nonce
    return redirect(google.authorize_url(url_for("auth.google_callback", _external=True), state, nonce))


@bp.route("/auth/google/callback")
def google_callback():
    state, nonce = session.pop("g_state", ""), session.pop("g_nonce", "")
    err = request.args.get("error", "")
    if err == "access_denied":
        return _google_fail("Google didn't allow the sign-in. If it was cancelled, try again. If RoadSense is still in "
                            "Testing on Google Cloud, the Gmail address must be added as a test user.")
    if err:
        return _google_fail("Google sign-in didn't finish. Try again.")
    sent = request.args.get("state", "")
    if not state or not sent or not secrets.compare_digest(state, sent):
        return _google_fail("That sign-in link expired. Start again from the Sign In page.")
    code = request.args.get("code", "")
    if not code or not google.enabled():
        return _google_fail("Google sign-in did not finish. Try again.")
    try:
        who = google.identify(code, url_for("auth.google_callback", _external=True), nonce)
    except google.GoogleError as exc:
        return _google_fail(str(exc))

    conn = db.get_db()
    row = conn.execute("SELECT * FROM users WHERE google_sub = ?", (who["sub"],)).fetchone()
    if row is None:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (who["email"],)).fetchone()
        if row is not None and row["google_sub"] and row["google_sub"] != who["sub"]:
            return _google_fail("That email belongs to an account linked to a different Google account.")
    if row is not None:
        if row["role"] == "admin":          # administrators log in with their email and password only
            return _google_fail("Administrator accounts sign in with email and password, not Google.")
        if not row["active"]:
            return _google_fail("This account is deactivated. Ask the Security Services office.")
        if not row["google_sub"]:
            # An account made with an email and password meets Google for the first time. Sign-up does not check
            # the email, so someone else could have made it: ask for its password once before joining the two.
            session.clear()
            session["google_link"] = {"uid": row["id"], "sub": who["sub"], "email": who["email"], "t": time.time()}
            return redirect(url_for("auth.google_link"))
        session.clear()
        return _signed_in(row)
    # a new person: the office still needs a mobile number to send alerts to
    session["google_new"] = who
    return redirect(url_for("auth.google_signup"))


@bp.route("/auth/google/link", methods=["GET", "POST"])
def google_link():
    pending = session.get("google_link")
    if g.user or not pending:
        return redirect(utils.home_for(g.user) if g.user else url_for("auth.login"))
    row = None
    if time.time() - pending["t"] <= 600:
        row = db.get_db().execute(
            "SELECT * FROM users WHERE id = ? AND active = 1 AND role = 'user' AND google_sub IS NULL",
            (pending["uid"],)).fetchone()
    if row is None:
        session.pop("google_link", None)
        return _google_fail("That took too long. Start again with Continue with Google.")
    if request.method == "POST":
        key = (request.remote_addr, pending["email"])          # the same limit as the Log in page
        if _locked(key):
            flash("Too many attempts. Try again in a few minutes.", "error")
            return render_template("google_link.html", email=pending["email"]), 429
        if check_password_hash(row["password_hash"], request.form.get("password", "")):
            _failures().pop(key, None)
            conn = db.get_db()
            conn.execute("UPDATE users SET google_sub = ? WHERE id = ?", (pending["sub"], row["id"]))
            conn.commit()
            session.clear()
            flash("Google is connected. Next time, choose Continue with Google.", "ok")
            return _signed_in(row)
        entry = _failures().setdefault(key, [0, time.time()])
        entry[0] += 1
        flash("Incorrect password.", "error")
        return render_template("google_link.html", email=pending["email"]), 401
    return render_template("google_link.html", email=pending["email"])


@bp.route("/signup/google", methods=["GET", "POST"])
def google_signup():
    who = session.get("google_new")
    if g.user or not who:
        return redirect(utils.home_for(g.user) if g.user else url_for("auth.signup"))
    form = {"full_name": who.get("name", "")}
    if request.method == "POST":
        form = {k: request.form.get(k, "").strip() for k in ("full_name", "phone", "gate_pass_no", "plate", "vehicle_type")}
        errors = []
        if not 2 <= len(form["full_name"]) <= 80:
            errors.append("Enter your full name.")
        phone = utils.normalize_phone(form["phone"])
        if not phone:
            errors.append("Enter a Philippine mobile number, like 09171234567. SMS alerts go here.")
        if len(form["gate_pass_no"]) > 30:
            errors.append("The gate pass number is too long.")
        plate = utils.normalize_plate(form["plate"])
        if plate and not utils.valid_plate(plate):
            errors.append("Enter a valid plate number, like ABC 1234.")
        vtype = form["vehicle_type"] if form["vehicle_type"] in ("car", "motorcycle", "other") else "car"
        conn = db.get_db()
        if not errors:
            if conn.execute("SELECT 1 FROM users WHERE email = ?", (who["email"],)).fetchone():
                session.pop("google_new", None)
                return _google_fail("An account with this email already exists. Log in with Google again.")
            if plate and conn.execute("SELECT 1 FROM vehicles WHERE plate = ?", (plate,)).fetchone():
                errors.append("This plate is already registered. Ask the Security Services office if it's yours.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            return render_template("google_signup.html", form=form, email=who["email"]), 400
        now = utils.now_str()
        cur = conn.execute(
            "INSERT INTO users(full_name, email, phone, gate_pass_no, password_hash, google_sub, role, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'user', ?)",
            (form["full_name"], who["email"], phone, form["gate_pass_no"] or None,
             generate_password_hash(secrets.token_urlsafe(32)), who["sub"], now))   # no password: Google is the way in
        if plate:
            conn.execute("INSERT INTO vehicles(user_id, plate, vehicle_type, verified, created_at) VALUES (?, ?, ?, 0, ?)",
                         (cur.lastrowid, plate, vtype, now))
        conn.commit()
        session.clear()
        session["uid"] = cur.lastrowid
        session["launch"] = True             # the first page opens like an app launching
        flash("Account created. Violations are linked to you once the Security Services "
              "office verifies your plate.", "ok")
        return redirect(url_for("user.dashboard"))
    return render_template("google_signup.html", form=form, email=who["email"])


@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    if g.user:
        return redirect(utils.home_for(g.user))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        passed, why = captcha.verify(request.form.get("cf-turnstile-response"), request.remote_addr)
        if not passed:
            flash(why, "error")
            return render_template("forgot.html", email=email), 400
        conn = db.get_db()
        row = conn.execute("SELECT * FROM users WHERE email = ? AND active = 1", (email,)).fetchone()
        session["reset_uid"] = row["id"] if row else 0
        if row:
            last = conn.execute("SELECT sent_at FROM password_resets WHERE user_id = ?", (row["id"],)).fetchone()
            if not last or time.time() - last["sent_at"] >= RESEND_SECONDS:
                code = f"{secrets.randbelow(10 ** 6):06d}"
                now = time.time()
                conn.execute("INSERT OR REPLACE INTO password_resets(user_id, code_hash, expires_at, attempts, sent_at) "
                             "VALUES (?, ?, ?, 0, ?)", (row["id"], generate_password_hash(code),
                                                        now + RESET_MINUTES * 60, now))
                conn.commit()
                if row["phone"]:
                    sms.send_code(row["phone"], code)       # the same code goes to the phone and to the email
                mailer.send_code(row["email"], code)
        # The same answer whether or not the account exists, so the form cannot be used to find accounts.
        flash("If that email has an account, a 6-digit code was sent to its mobile number and email.",
              "ok")
        return redirect(url_for("auth.reset"))
    return render_template("forgot.html", email="")


@bp.route("/reset", methods=["GET", "POST"])
def reset():
    if g.user:
        return redirect(utils.home_for(g.user))
    uid = session.get("reset_uid") or 0
    if request.method == "POST":
        code = request.form.get("code", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        conn = db.get_db()
        row = conn.execute("SELECT * FROM password_resets WHERE user_id = ?", (uid,)).fetchone()
        valid = bool(row) and time.time() < row["expires_at"] and row["attempts"] < RESET_TRIES
        if valid and not check_password_hash(row["code_hash"], code):
            conn.execute("UPDATE password_resets SET attempts = attempts + 1 WHERE user_id = ?", (uid,))
            conn.commit()
            valid = False
        if not valid:
            flash("This code is invalid or has expired. Request a new one.", "error")
            return render_template("reset.html"), 400
        errors = []
        if len(password) < 8:
            errors.append("Use a password with at least 8 characters.")
        if password != confirm:
            errors.append("The two passwords don't match.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            return render_template("reset.html"), 400
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(password), uid))
        conn.execute("DELETE FROM password_resets WHERE user_id = ?", (uid,))
        conn.commit()
        session.clear()
        flash("Password changed. Sign in with your new password.", "ok")
        return redirect(url_for("auth.login"))
    return render_template("reset.html")


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("auth.landing"))

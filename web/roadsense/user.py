"""Driver pages: dashboard, own violations and appeals, vehicles, profile."""
from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template,
                   request, send_from_directory, url_for)

from . import db, security, undo, utils

bp = Blueprint("user", __name__, url_prefix="/me")


@bp.before_request
def _guard():
    if g.user is None:
        return redirect(url_for("auth.login"))
    if g.user["role"] == "admin":
        return redirect(url_for("admin.dashboard"))


@bp.route("/")
def dashboard():
    conn = db.get_db()
    uid = g.user["id"]
    total = conn.execute(
        "SELECT COUNT(*) FROM violations WHERE user_id = ? AND status != 'dismissed'", (uid,)).fetchone()[0]
    open_count = conn.execute(
        "SELECT COUNT(*) FROM violations WHERE user_id = ? AND status = 'flagged'", (uid,)).fetchone()[0]
    recent = conn.execute(
        "SELECT * FROM violations WHERE user_id = ? ORDER BY detected_at DESC, id DESC LIMIT 5",
        (uid,)).fetchall()
    unverified = conn.execute(
        "SELECT plate FROM vehicles WHERE user_id = ? AND verified = 0", (uid,)).fetchall()
    has_vehicle = conn.execute("SELECT 1 FROM vehicles WHERE user_id = ?", (uid,)).fetchone()
    overall = conn.execute(
        "SELECT COUNT(*) FROM violations WHERE status != 'dismissed'").fetchone()[0]
    return render_template("user/dashboard.html", total=total, open_count=open_count,
                           recent=recent, unverified=unverified, has_vehicle=bool(has_vehicle),
                           overall=overall)


@bp.route("/violations")
def violations():
    """The driver's own violations, with the same filters as the administrator's list."""
    where, params = utils.violation_filters(request.args)
    rows = db.get_db().execute(
        "SELECT v.* FROM violations v WHERE " + " AND ".join(["v.user_id = ?"] + where) +
        " ORDER BY v.detected_at DESC, v.id DESC", [g.user["id"]] + params).fetchall()
    args = {k: v for k, v in request.args.items() if v}
    return render_template("user/violations.html", rows=rows, args=args)


def _own_violation(vid):
    v = db.get_db().execute(
        "SELECT * FROM violations WHERE id = ? AND user_id = ?", (vid, g.user["id"])).fetchone()
    if v is None:
        abort(404)
    return v


@bp.route("/violations/<int:vid>")
def violation_detail(vid):
    v = _own_violation(vid)
    conn = db.get_db()
    appeals = conn.execute(
        "SELECT * FROM appeals WHERE violation_id = ? ORDER BY id", (vid,)).fetchall()
    # where the alerts went: the number and address of the last message of each kind
    sms_to = conn.execute("SELECT phone FROM sms_log WHERE violation_id = ? ORDER BY id DESC LIMIT 1", (vid,)).fetchone()
    email_to = conn.execute("SELECT address FROM email_log WHERE violation_id = ? ORDER BY id DESC LIMIT 1", (vid,)).fetchone()
    return render_template("user/violation.html", v=v, appeals=appeals,
                           can_appeal=(v["status"] == "flagged" and not appeals),
                           sms_to=sms_to["phone"] if sms_to else g.user["phone"],
                           email_to=email_to["address"] if email_to else g.user["email"])


@bp.route("/violations/<int:vid>/appeal", methods=["POST"])
def appeal(vid):
    v = _own_violation(vid)
    conn = db.get_db()
    kind = request.form.get("kind")
    message = request.form.get("message", "").strip()
    if v["status"] != "flagged" or conn.execute(
            "SELECT 1 FROM appeals WHERE violation_id = ?", (vid,)).fetchone():
        flash("This violation already has an appeal or is closed.", "error")
    elif kind not in ("apology", "dispute") or not 10 <= len(message) <= 1000:
        flash("Pick a type and write between 10 and 1000 characters.", "error")
    else:
        conn.execute(
            "INSERT INTO appeals(violation_id, user_id, kind, message, created_at) VALUES (?, ?, ?, ?, ?)",
            (vid, g.user["id"], kind, message, utils.now_str()))
        conn.execute("UPDATE violations SET status = 'under_review' WHERE id = ?", (vid,))
        conn.commit()
        flash("Appeal sent to the Security Services office.", "ok")
    return redirect(url_for("user.violation_detail", vid=vid))


@bp.route("/evidence/<int:vid>")
def evidence(vid):
    v = _own_violation(vid)
    if not v["image_path"]:
        abort(404)
    resp = send_from_directory(current_app.config["EVIDENCE_DIR"], v["image_path"])
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


@bp.route("/clip/<int:vid>")
def clip(vid):
    v = _own_violation(vid)
    if not v["video_path"]:
        abort(404)
    resp = send_from_directory(current_app.config["EVIDENCE_DIR"], v["video_path"], mimetype="video/mp4")
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


@bp.route("/sound/<int:vid>")
def sound(vid):
    v = _own_violation(vid)
    if not v["audio_path"]:
        abort(404)
    resp = send_from_directory(current_app.config["EVIDENCE_DIR"], v["audio_path"], mimetype="audio/wav")
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


@bp.route("/vehicles", methods=["GET", "POST"])
def vehicles():
    conn = db.get_db()
    if request.method == "POST":
        plate = utils.normalize_plate(request.form.get("plate", ""))
        vtype = request.form.get("vehicle_type")
        vtype = vtype if vtype in ("car", "motorcycle", "other") else "car"
        if not utils.valid_plate(plate):
            flash("Enter a valid plate number, like ABC 1234.", "error")
        elif conn.execute("SELECT 1 FROM vehicles WHERE plate = ?", (plate,)).fetchone():
            flash("This plate is already registered. Ask the Security Services office if it's yours.", "error")
        else:
            conn.execute(
                "INSERT INTO vehicles(user_id, plate, vehicle_type, verified, created_at) VALUES (?, ?, ?, 0, ?)",
                (g.user["id"], plate, vtype, utils.now_str()))
            conn.commit()
            flash(f"{plate} added. It will show violations after the office verifies it.", "ok")
        return redirect(url_for("user.vehicles"))
    rows = conn.execute("SELECT * FROM vehicles WHERE user_id = ? ORDER BY plate", (g.user["id"],)).fetchall()
    return render_template("user/vehicles.html", rows=rows)


@bp.route("/vehicles/<int:vid>/remove", methods=["POST"])
def remove_vehicle(vid):
    conn = db.get_db()
    row = conn.execute("SELECT * FROM vehicles WHERE id = ? AND user_id = ?", (vid, g.user["id"])).fetchone()
    if row is None:
        abort(404)
    if row["verified"]:
        flash("Verified plates can only be removed by the Security Services office.", "error")
    else:
        keep = undo.Undo(f"{utils.format_plate(row['plate'])} removed.", f"{utils.format_plate(row['plate'])} is back.")
        keep.take("vehicles", "id", [vid])
        conn.execute("DELETE FROM vehicles WHERE id = ?", (vid,))
        conn.commit()
        keep.save()
    return redirect(url_for("user.vehicles"))


@bp.route("/profile", methods=["GET", "POST"])
def profile():
    if request.method == "POST":
        category, message = utils.update_account(g.user, request.form, phone_required=True)
        flash(message, category)
        return redirect(url_for("user.profile"))
    return render_template("user/profile.html", **security.page_context())


# ---------- two-step sign-in and notifications on this device: the same as an administrator's (security.py) ----------
@bp.route("/two-step/start", methods=["POST"])
def two_step_start():
    return security.two_step_start(url_for("user.profile"))


@bp.route("/two-step/cancel", methods=["POST"])
def two_step_cancel():
    return security.two_step_cancel(url_for("user.profile"))


@bp.route("/two-step/confirm", methods=["POST"])
def two_step_confirm():
    return security.two_step_confirm(url_for("user.profile"), flash)


@bp.route("/two-step/codes", methods=["POST"])
def two_step_codes():
    return security.two_step_codes(url_for("user.profile"), flash)


@bp.route("/two-step/off", methods=["POST"])
def two_step_off():
    return security.two_step_off(url_for("user.profile"), flash)


@bp.route("/push/key")
def push_key():
    return security.push_key()


@bp.route("/push/subscribe", methods=["POST"])
def push_subscribe():
    return security.push_subscribe()


@bp.route("/push/unsubscribe", methods=["POST"])
def push_unsubscribe():
    return security.push_unsubscribe()


@bp.route("/push/test", methods=["POST"])
def push_test():
    return security.push_test("You will be told here when a violation is recorded for your vehicle.", "/me/violations")

@bp.route("/faceid/add", methods=["POST"])
def face_add():
    return security.face_add()


@bp.route("/faceid/remove", methods=["POST"])
def face_remove():
    return security.face_remove(url_for("user.profile"), flash)


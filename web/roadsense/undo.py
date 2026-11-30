"""Undo for a few seconds after deleting something or turning an account off.

Before a delete (or a deactivation) the rows it is about to change are copied into undo_log, and any photo, video
or sound file is moved into evidence/_undo instead of being erased. For SECONDS afterwards the person who did it sees a
small toast with an Undo button; pressing it puts every copied row back exactly as it was and moves the files back.
After that the copy is thrown away and the files are erased for good (purge, run by the background loop and on every
new delete). The server keeps the copy a little longer than the toast shows (GRACE), so a slow click still works."""
import json
import os
import secrets
import shutil
import sqlite3
import time

from flask import Blueprint, abort, current_app, flash, g, redirect, request, session, url_for

from . import db

SECONDS = 10            # what the toast counts down
GRACE = 20              # extra time the server still accepts an Undo (a slow network, a busy computer)
ORDER = ("users", "vehicles", "violations", "appeals", "sms_log", "email_log", "password_resets", "face_ids")   # parents first
KEY = {"password_resets": "user_id"}                                                             # others: id

bp = Blueprint("undo", __name__)


def _trash_dir():
    return os.path.join(current_app.config["EVIDENCE_DIR"], "_undo")


class Undo:
    """Collects the rows (as they are before the change) and the files of one delete."""

    def __init__(self, message, undone):
        self.message = message            # the toast: "Violation RS-20261128-00012 deleted."
        self.undone = undone              # after Undo: "Violation RS-20261128-00012 is back."
        self.rows = {t: {} for t in ORDER}
        self.files = []

    def take(self, table, column, values):
        """Copy every row of table whose column is one of values. The first copy of a row wins: it is the state
        from before the change."""
        assert table in ORDER and column.replace("_", "").isalpha()
        conn, values, key = db.get_db(), list(values), KEY.get(table, "id")
        for i in range(0, len(values), 500):
            part = values[i:i + 500]
            marks = ",".join("?" * len(part))
            for row in conn.execute(f"SELECT * FROM {table} WHERE {column} IN ({marks})", part):
                self.rows[table].setdefault(row[key], dict(row))
        return self

    def keep_file(self, name):
        """Move an evidence file aside instead of erasing it, so Undo can bring it back."""
        if not name:
            return
        name = os.path.basename(name)                     # never leave the evidence folder
        src = os.path.join(current_app.config["EVIDENCE_DIR"], name)
        if os.path.isfile(src):
            os.makedirs(_trash_dir(), exist_ok=True)
            try:
                os.replace(src, os.path.join(_trash_dir(), name))
                self.files.append(name)
            except OSError:
                pass

    def save(self):
        """Store the copy and show the toast to the person who did it."""
        purge()
        token = secrets.token_urlsafe(18)
        data = {t: list(r.values()) for t, r in self.rows.items() if r}
        data["_undone"] = self.undone
        conn = db.get_db()
        conn.execute("INSERT INTO undo_log(token, user_id, message, data, files, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                     (token, g.user["id"], self.message, json.dumps(data), json.dumps(self.files),
                      time.time() + SECONDS))
        conn.commit()
        session["undo"] = {"token": token, "message": self.message, "until": time.time() + SECONDS}
        return token


def toast():
    """The toast for the page being drawn: the last change of this person, while it can still be undone."""
    t = session.get("undo")
    if not t:
        return None
    left = t.get("until", 0) - time.time()
    if left < 1:
        session.pop("undo", None)
        return None
    return {"token": t["token"], "message": t["message"], "left": round(left, 1), "total": SECONDS}


def _restore(conn, data):
    for table in ORDER:
        key = KEY.get(table, "id")
        for row in data.get(table, ()):
            cols = list(row)
            if conn.execute(f"SELECT 1 FROM {table} WHERE {key} = ?", (row[key],)).fetchone():
                sets = ", ".join(f"{c} = ?" for c in cols if c != key)
                conn.execute(f"UPDATE {table} SET {sets} WHERE {key} = ?",
                             [row[c] for c in cols if c != key] + [row[key]])
            else:
                conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             [row[c] for c in cols])


@bp.route("/undo", methods=["POST"])
def undo():
    if g.get("user") is None:
        return redirect(url_for("auth.login"))
    token = request.form.get("token", "")
    back = request.form.get("back", "")
    if not (back.startswith("/") and not back.startswith("//") and "\\" not in back and "\n" not in back):
        back = url_for("admin.dashboard" if g.user["role"] == "admin" else "user.dashboard")
    conn = db.get_db()
    row = conn.execute("SELECT * FROM undo_log WHERE token = ? AND user_id = ?", (token, g.user["id"])).fetchone()
    if session.get("undo", {}).get("token") == token:
        session.pop("undo", None)
    if row is None or row["expires_at"] + GRACE < time.time():
        flash("It's too late to undo that.", "error")
        return redirect(back)
    data = json.loads(row["data"])
    try:
        _restore(conn, data)
    except sqlite3.IntegrityError:
        # something new took its place in the meantime (the same plate registered again, say)
        conn.rollback()
        flash("That couldn't be undone: something new has taken its place since.", "error")
        return redirect(back)
    conn.execute("DELETE FROM undo_log WHERE token = ?", (token,))
    conn.commit()
    for name in json.loads(row["files"]):
        try:
            os.replace(os.path.join(_trash_dir(), name), os.path.join(current_app.config["EVIDENCE_DIR"], name))
        except OSError:
            pass
    # offense numbers are worked out again for everyone the change touched
    users = {r.get("user_id") for t in ("violations", "vehicles") for r in data.get(t, ())} | \
            {r["id"] for r in data.get("users", ())}
    plates = {r.get("plate") for t in ("violations", "vehicles") for r in data.get(t, ())}
    for uid in users - {None}:
        db.recompute_offenses(uid)
    for plate in plates:
        db.recompute_plate_offenses(plate)
    session["restored"] = ([f"violation-{r['id']}" for r in data.get("violations", ())] +
                           [f"vehicle-{r['id']}" for r in data.get("vehicles", ())] +
                           [f"user-{r['id']}" for r in data.get("users", ())])[:60]   # a page shows 20 rows
    flash(data.get("_undone") or "Undone.", "ok")
    return redirect(back)


def purge():
    """Throw away copies whose time is over, and erase their files for good."""
    conn = db.get_db()
    old = conn.execute("SELECT token, files FROM undo_log WHERE expires_at < ?", (time.time() - GRACE,)).fetchall()
    for row in old:
        for name in json.loads(row["files"]):
            try:
                os.remove(os.path.join(_trash_dir(), os.path.basename(name)))
            except OSError:
                pass
        conn.execute("DELETE FROM undo_log WHERE token = ?", (row["token"],))
    if old:
        conn.commit()


def clean_start():
    """When the website starts, nothing from before can still be undone: erase what was set aside."""
    db.get_db().execute("DELETE FROM undo_log")
    db.get_db().commit()
    shutil.rmtree(_trash_dir(), ignore_errors=True)

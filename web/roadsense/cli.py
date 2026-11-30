"""Command-line helpers:

  flask --app roadsense create-admin     create an administrator account
  flask --app roadsense reset-password   set a new password for any account (an administrator who forgot theirs)
  flask --app roadsense seed-demo        add sample drivers and violations for screenshots
"""
import getpass
import random
from datetime import datetime, timedelta

import click
from werkzeug.security import generate_password_hash

from . import db, utils


def register(app):
    @app.cli.command("create-admin")
    @click.option("--email", prompt=True)
    @click.option("--name", prompt="Full name")
    def create_admin(email, name):
        password = getpass.getpass("Password (at least 8 characters): ")
        if len(password) < 8:
            raise click.ClickException("The password needs at least 8 characters.")
        conn = db.get_db()
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (email.strip().lower(),)).fetchone():
            raise click.ClickException("An account with this email already exists.")
        conn.execute(
            "INSERT INTO users(full_name, email, password_hash, role, created_at) VALUES (?, ?, ?, 'admin', ?)",
            (name.strip(), email.strip().lower(), generate_password_hash(password), utils.now_str()))
        conn.commit()
        click.echo("Administrator created. Log in at /login.")

    @app.cli.command("reset-password")
    @click.option("--email", prompt="Email of the account")
    @click.password_option("--password", prompt="New password (at least 8 characters)", confirmation_prompt=True,
                           help="Leave this out: you are asked for it, so it is not kept in the terminal history.")
    def reset_password(email, password):
        """Set a new password for an account. Run it on the computer that runs RoadSense: that is the proof of who you are."""
        if len(password) < 8:
            raise click.ClickException("The password needs at least 8 characters.")
        conn = db.get_db()
        row = conn.execute("SELECT id, role, active FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
        if row is None:
            raise click.ClickException("No account has that email. Check the spelling.")
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(password), row["id"]))
        conn.execute("DELETE FROM password_resets WHERE user_id = ?", (row["id"],))   # an old code must not work any more
        conn.commit()
        app.extensions.get("login_failures", {}).clear()                              # lift any log-in lockout
        click.echo(f"Password changed for {email.strip().lower()} ({'administrator' if row['role'] == 'admin' else 'driver'}). Log in at /login.")
        if not row["active"]:
            click.echo("Note: this account is deactivated, so it still cannot log in. An administrator can reactivate it on the Drivers page.")

    @app.cli.command("seed-demo")
    def seed_demo():
        """Sample data. The demo drivers all use the password 'demo12345'."""
        conn = db.get_db()
        if conn.execute("SELECT 1 FROM users WHERE email = 'demo.driver1@example.com'").fetchone():
            raise click.ClickException("Demo data is already there.")
        now = utils.now_str()
        drivers = [
            ("Demo Driver One", "demo.driver1@example.com", "09171234567", "ABC1234", "car"),
            ("Demo Driver Two", "demo.driver2@example.com", "09181234567", "XYZ789", "motorcycle"),
        ]
        ids = []
        for name, email, phone, plate, vtype in drivers:
            cur = conn.execute(
                "INSERT INTO users(full_name, email, phone, password_hash, role, created_at) "
                "VALUES (?, ?, ?, ?, 'user', ?)",
                (name, email, phone, generate_password_hash("demo12345"), now))
            vcur = conn.execute(
                "INSERT INTO vehicles(user_id, plate, vehicle_type, verified, created_at) VALUES (?, ?, ?, 1, ?)",
                (cur.lastrowid, plate, vtype, now))
            ids.append((cur.lastrowid, vcur.lastrowid, plate))
        random.seed(7)
        start = datetime.strptime(now, utils.FMT)
        for i in range(24):
            uid, vid, plate = random.choice(ids + [(None, None, None)])
            when = start - timedelta(days=random.randint(0, 6), hours=random.randint(0, 8),
                                     minutes=random.randint(0, 59))
            vtype = random.choice(["speeding", "honking"])
            stamp = when.strftime(utils.FMT)
            cur = conn.execute(
                "INSERT INTO violations(type, plate, vehicle_id, user_id, speed_kmh, speed_limit, db_level, "
                "detected_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (vtype, plate or "QRS" + str(100 + i), vid, uid,
                 round(random.uniform(12, 26), 1) if vtype == "speeding" else None,
                 10 if vtype == "speeding" else None,
                 round(random.uniform(86, 102), 1) if vtype == "honking" else None, stamp, now))
            conn.execute("UPDATE violations SET record_id = ? WHERE id = ?",
                         (f"RS-{stamp[:10].replace('-', '')}-{cur.lastrowid:05d}", cur.lastrowid))
        conn.commit()
        for uid, _, _ in ids:
            db.recompute_offenses(uid)
        click.echo("Demo data added.")

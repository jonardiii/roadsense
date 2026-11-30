"""Email: violation alerts (sent with the text message) and the password reset code (it goes to the driver's
email as well as their phone).

It signs in to a Gmail account with an App password and sends through smtp.gmail.com. An App password is a
16-letter password Google makes for one app: the normal Gmail password does not work here. Any other SMTP
server can be used by setting ROADSENSE_SMTP_HOST and ROADSENSE_SMTP_PORT.
"""
import logging
import os
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr

from . import db, utils

log = logging.getLogger("roadsense.mail")


def credentials():
    """(address, app password). Environment variables win over the Settings page. Spaces are dropped from the
    password because Google shows it in four groups of four."""
    user = os.environ.get("ROADSENSE_SMTP_USER") or db.get_setting("smtp_user")
    password = os.environ.get("ROADSENSE_SMTP_PASSWORD") or db.get_setting("smtp_password")
    return (user or "").strip(), "".join((password or "").split())


def enabled():
    user, password = credentials()
    return bool(user and password)


def _deliver(to, subject, body):
    """One attempt. Returns (status, detail): sent, or failed with a reason that is safe to show to an admin."""
    user, password = credentials()
    if not (user and password):
        return "skipped", "Email is not set up"
    host = os.environ.get("ROADSENSE_SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("ROADSENSE_SMTP_PORT", "587"))
    msg = EmailMessage()
    msg["Subject"], msg["To"], msg["From"] = subject, to, formataddr(("RoadSense", user))
    msg.set_content(body)
    try:
        ctx = ssl.create_default_context()
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=15, context=ctx)
        else:
            server = smtplib.SMTP(host, port, timeout=15)
        with server:
            if port != 465:
                server.starttls(context=ctx)
            server.login(user, password)
            server.send_message(msg)
        return "sent", "Sent"
    except smtplib.SMTPAuthenticationError:
        return "failed", "Gmail refused the address or App password. Make an App password and paste it again."
    except smtplib.SMTPRecipientsRefused:
        return "failed", "Gmail would not send to this address. Check the driver's email."
    except smtplib.SMTPResponseException as exc:
        # 4xx is a passing problem on Gmail's side (busy, too many at once): worth trying again later
        return ("queued" if 400 <= exc.smtp_code < 500 else "failed"), f"Gmail answered {exc.smtp_code}"
    except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, socket.timeout, OSError) as exc:
        return "queued", f"Could not reach Gmail: {exc}"
    except smtplib.SMTPException as exc:
        return "failed", f"Could not send: {exc}"


def send_code(to, code, purpose="reset"):
    """Email a 6-digit code (a password reset, or the check on first-time setup). Never raises, and the code is never
    logged. Returns the status."""
    if purpose == "setup":
        status, detail = _deliver(
            to, "Your RoadSense setup code",
            f"Your RoadSense setup code is {code}.\n\n"
            "Enter it on the Set up page to finish creating the administrator account. It expires in 10 minutes.\n"
            "If you did not start this, ignore this email: no account was made.\n")
    else:
        status, detail = _deliver(
            to, "Your RoadSense password reset code",
            f"Your RoadSense password reset code is {code}.\n\n"
            "It expires in 10 minutes. Do not share it with anyone.\n"
            "If you did not ask to reset your password, ignore this email: your password has not changed.\n")
    if status == "queued":
        status = "failed"                     # a code is not tried again later: it is simply not sent
    if status == "failed":
        log.warning("Code email not sent: %s", detail)
    return status


def send_test(to):
    """A test message for the Settings page. Returns (status, detail): sent or failed."""
    status, detail = _deliver(to, "RoadSense test email",
                    "This is a test from RoadSense. Drivers can now get violation alerts and password reset codes "
                    "by email too (violation emails are sent when Violation emails is set to Live).\n")
    return ("failed" if status == "queued" else status), detail


# ---------- violation alerts ----------
MAX_ATTEMPTS = 30           # about half an hour of tries at one a minute, then the email is marked failed


def compose_violation(v, name=None):
    """(subject, body) of the email about one violation. v is its row in the violations table."""
    what = "Speeding" if v["type"] == "speeding" else "Horn"
    plate = utils.format_plate(v["plate"]) if v["plate"] else "your vehicle"
    lines = [f"Hello {name}," if name else "Hello,", "",
             f"{plate[0].upper() + plate[1:]} was recorded {'speeding' if v['type'] == 'speeding' else 'honking'} at the Bukidnon State University campus gate.", "",
             f"Record:   {v['record_id'] or v['id']}",
             f"When:     {utils.fmt_dt(v['detected_at'])}"]
    if v["plate"]:
        lines.append(f"Plate:    {plate}")
    if v["type"] == "speeding" and v["speed_kmh"] is not None:
        limit = f" (limit {v['speed_limit']:g} km/h)" if v["speed_limit"] else ""
        lines.append(f"Speed:    {v['speed_kmh']:.1f} km/h{limit}")
    elif v["type"] != "speeding" and v["db_level"]:
        lines.append(f"Horn:     {v['db_level']:.1f} dB")
    if v["offense_no"]:
        lines.append(f"Offense:  #{v['offense_no']}. {utils.next_step(v['offense_no'])}")
    base = (db.get_setting("public_url") or "").strip().rstrip("/")
    evidence = "the photo and the video clip" if v["video_path"] else "the photo"
    lines += ["", f"Sign in to RoadSense to see {evidence} and to send an appeal (a letter of apology "
              "or a dispute)" + (":" if base else ".")]
    if base:
        lines.append(f"{base}/me/violations/{v['id']}")
    lines += ["", "This is an automatic message from RoadSense. Replies aren't read."]
    subject = f"RoadSense: {what} violation, {plate}" + (f" (offense #{v['offense_no']})" if v["offense_no"] else "")
    return subject, "\n".join(lines) + "\n"


def send_violation(violation_id, to, subject, body):
    """Send or log one violation email, following the Violation emails mode. Returns a short status string,
    the same words the text messages use: sent, queued (no internet: tried again every minute), failed,
    logged (test mode) or skipped (off)."""
    mode = db.get_setting("email_mode", "log")
    status, detail = "skipped", "Violation emails are turned off"
    if mode == "log":
        status, detail = "logged", "Dry run: not sent"
    elif mode == "live":
        status, detail = _deliver(to, subject, body)
        if status == "skipped":
            status, detail = "failed", "Gmail is not set up on the Settings page"
    conn = db.get_db()
    conn.execute(
        "INSERT INTO email_log(violation_id, address, subject, body, status, detail, attempts, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (violation_id, to, subject, body, status, detail, 1 if mode == "live" else 0, utils.now_str()),
    )
    conn.commit()
    if status in ("queued", "failed"):
        log.warning("Violation email not sent yet: %s", detail)
    return status


def retry_one(row):
    """Try a queued or failed email again now. Updates its log row and the violation. Returns the status."""
    conn = db.get_db()
    if db.get_setting("email_mode", "log") != "live":
        return row["status"]
    status, detail = _deliver(row["address"], row["subject"], row["body"])
    if status == "skipped":
        status, detail = "failed", "Gmail is not set up on the Settings page"
    attempts = (row["attempts"] or 0) + 1
    if status == "queued" and attempts >= MAX_ATTEMPTS:
        status, detail = "failed", f"Gave up after {attempts} attempts. {detail}"
    conn.execute("UPDATE email_log SET status = ?, detail = ?, attempts = ? WHERE id = ?",
                 (status, detail, attempts, row["id"]))
    if row["violation_id"]:
        conn.execute("UPDATE violations SET email_status = ? WHERE id = ?", (status, row["violation_id"]))
    conn.commit()
    return status


def retry_pending():
    """Try every queued email once, oldest first, stopping at the first that still cannot reach Gmail."""
    conn = db.get_db()
    done = 0
    for row in conn.execute("SELECT * FROM email_log WHERE status = 'queued' ORDER BY id").fetchall():
        if retry_one(row) == "queued":
            break
        done += 1
    return done

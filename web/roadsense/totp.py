"""Two-step sign-in for administrators: after the password, a 6-digit code from an authenticator app on their phone
(Google Authenticator, Microsoft Authenticator, Apple's Passwords, Authy...). The codes are TOTP (RFC 6238): the app
and the website share a secret once (the QR code) and each work out the same code every 30 seconds, without the
internet. Eight one-time backup codes are for a lost phone. A code is accepted once only."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from urllib.parse import quote

from werkzeug.security import check_password_hash, generate_password_hash

STEP = 30
DIGITS = 6


def new_secret():
    return base64.b32encode(os.urandom(20)).decode().rstrip("=")


def _key(secret):
    s = secret.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def code_at(secret, step):
    mac = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    n = (struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** DIGITS)
    return str(n).zfill(DIGITS)


def check(secret, code, last_step=0, now=None):
    """The time step the code belongs to when it is right (this one, or one either side for a phone clock a little
    off) and newer than the last one used; otherwise None."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != DIGITS or not secret:
        return None
    now_step = int((time.time() if now is None else now) // STEP)
    for step in (now_step, now_step - 1, now_step + 1):
        if step > (last_step or 0) and hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def uri(secret, account):
    label = quote(f"RoadSense:{account}")
    return f"otpauth://totp/{label}?secret={secret}&issuer=RoadSense&digits={DIGITS}&period={STEP}"


def qr_svg(text):
    """The QR code as an SVG for the page, or None without the segno package (the key is shown to type in)."""
    try:
        import segno
    except ImportError:
        return None
    import io
    out = io.BytesIO()
    segno.make(text, error="m").save(out, kind="svg", scale=5, border=2, dark="#111", light="#fff", xmldecl=False,
                                     svgns=True, nl=False)
    return out.getvalue().decode()


def new_backup_codes(n=8):
    """(codes to show once, their hashes to keep)."""
    codes = [f"{secrets.randbelow(10 ** 4):04d}-{secrets.randbelow(10 ** 4):04d}" for _ in range(n)]
    return codes, json.dumps([generate_password_hash(c) for c in codes])


def use_backup_code(stored, code):
    """(True, the hashes left) when the code is one of them; it cannot be used again."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != 8:
        return False, stored
    code = f"{code[:4]}-{code[4:]}"
    hashes = json.loads(stored or "[]")
    for h in hashes:
        if check_password_hash(h, code):
            hashes.remove(h)
            return True, json.dumps(hashes)
    return False, stored

"""Sign in with Google (OpenID Connect, authorization-code flow). No extra packages needed.

The browser goes to Google, the driver picks an account, Google sends the browser back with a one-time
code, and this server swaps the code for an ID token over HTTPS. Because the token comes straight from
Google over TLS, its signature does not have to be checked again (Google's own guidance); what is checked
is who it is for (aud), who made it (iss), that it has not expired, that it answers this very request
(nonce) and that Google has verified the email address.
"""
import base64
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import db

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")


class GoogleError(Exception):
    """Something went wrong signing in with Google. The message is safe to show to the person."""


def credentials():
    """(client_id, client_secret). Environment variables win over the Settings page."""
    cid = os.environ.get("ROADSENSE_GOOGLE_CLIENT_ID") or db.get_setting("google_client_id")
    secret = os.environ.get("ROADSENSE_GOOGLE_CLIENT_SECRET") or db.get_setting("google_client_secret")
    return (cid or "").strip(), (secret or "").strip()


def enabled():
    cid, secret = credentials()
    return bool(cid and secret)


def authorize_url(redirect_uri, state, nonce):
    cid, _ = credentials()
    return AUTH_URL + "?" + urlencode({
        "client_id": cid, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": "openid email profile", "state": state, "nonce": nonce,
        "prompt": "select_account",
    })


def _post_token(code, redirect_uri):
    """Swap the one-time code for tokens. A separate function so tests can replace it."""
    cid, secret = credentials()
    body = urlencode({"code": code, "client_id": cid, "client_secret": secret,
                      "redirect_uri": redirect_uri, "grant_type": "authorization_code"}).encode()
    req = Request(TOKEN_URL, data=body, method="POST",
                  headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        raise GoogleError("Google did not accept the sign-in. Try again.") from exc
    except (URLError, OSError, ValueError) as exc:
        raise GoogleError("Could not reach Google. Check the internet connection and try again.") from exc


def _claims(id_token):
    try:
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload.encode()).decode("utf-8"))
    except (IndexError, ValueError, UnicodeDecodeError) as exc:
        raise GoogleError("Google sent something unreadable. Try again.") from exc


def identify(code, redirect_uri, nonce):
    """Exchange the code and return {sub, email, name} for the person who signed in, or raise GoogleError."""
    tokens = _post_token(code, redirect_uri)
    token = tokens.get("id_token") if isinstance(tokens, dict) else None
    if not token:
        raise GoogleError("Google did not say who you are. Try again.")
    c = _claims(token)
    cid, _ = credentials()
    aud = c.get("aud")
    if cid not in (aud if isinstance(aud, list) else [aud]):
        raise GoogleError("This sign-in was meant for another app.")
    if c.get("iss") not in ISSUERS:
        raise GoogleError("This sign-in did not come from Google.")
    if not isinstance(c.get("exp"), (int, float)) or c["exp"] < time.time() - 60:
        raise GoogleError("The sign-in expired. Try again.")
    if not nonce or c.get("nonce") != nonce:
        raise GoogleError("The sign-in does not match this browser. Try again.")
    email = str(c.get("email") or "").strip().lower()
    if not email or c.get("email_verified") not in (True, "true"):
        raise GoogleError("Google has not verified that email address, so it cannot be used.")
    if not c.get("sub"):
        raise GoogleError("Google did not say who you are. Try again.")
    return {"sub": str(c["sub"]), "email": email, "name": str(c.get("name") or "").strip()[:80]}

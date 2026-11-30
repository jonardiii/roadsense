"""A "are you a person?" check on the public forms (Sign up, Forgot password, and Log in after wrong passwords), with
Cloudflare Turnstile: free, no picture puzzles, and kinder to privacy than Google's reCAPTCHA. Most people only see a
small box that ticks itself.

It is off until a site key and a secret key from Cloudflare are saved in Settings (or set as the environment
variables ROADSENSE_TURNSTILE_SITE_KEY and ROADSENSE_TURNSTILE_SECRET). The visitor's browser needs the internet to
show the check, so leave it off on a campus network without internet."""
import json
import logging
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import db

log = logging.getLogger(__name__)
VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
LOGIN_AFTER = 2          # wrong passwords from one address before Log in asks for the check too


def keys():
    site = os.environ.get("ROADSENSE_TURNSTILE_SITE_KEY") or db.get_setting("turnstile_site_key", "")
    secret = os.environ.get("ROADSENSE_TURNSTILE_SECRET") or db.get_setting("turnstile_secret", "")
    return site.strip(), secret.strip()


def enabled():
    """On when both keys are there and the switch in Settings is not turned off (the keys are kept while it is off)."""
    site, secret = keys()
    return bool(site and secret) and db.get_setting("turnstile_off", "0") != "1"


def site_key():
    return keys()[0] if enabled() else ""


def verify(token, ip=None):
    """(passed, message). Off: always passes. A token is needed; if Cloudflare cannot be reached from this computer,
    the visitor is let through (logged), so an internet hiccup does not lock everyone out."""
    if not enabled():
        return True, ""
    if not token:
        return False, "Tick the \"I am human\" box first. If it does not appear, reload the page: it needs the internet."
    data = {"secret": keys()[1], "response": token}
    if ip:
        data["remoteip"] = ip
    try:
        with urlopen(Request(VERIFY_URL, data=urlencode(data).encode(), method="POST"), timeout=8) as resp:
            answer = json.loads(resp.read().decode() or "{}")
    except Exception as exc:  # noqa: BLE001 - Cloudflare unreachable from here: not the visitor's fault
        log.warning("Turnstile check could not reach Cloudflare (%s): let through", exc)
        return True, ""
    if answer.get("success"):
        return True, ""
    log.info("Turnstile check failed: %s", answer.get("error-codes"))
    return False, "The \"I am human\" check did not pass. Reload the page and try again."

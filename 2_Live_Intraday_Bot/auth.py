"""Zerodha login from the credentials file env/.env (git-ignored).

env/.env holds KITE_API_KEY, KITE_API_SECRET and KITE_REQUEST_TOKEN. The key and secret go in once.
Each trading morning:
  1. python auth.py url      -> prints the Zerodha login link (or bookmark it once; it never changes)
  2. log in; you land on your redirect page whose address contains request_token=XXXX
  3. paste XXXX into env/.env as KITE_REQUEST_TOKEN=XXXX and save
The running bot notices the new token within 15 seconds and logs in by itself. You can also run
  python auth.py             -> logs in right now with the token in env/.env

This module never prints or logs the key, secret or tokens.
"""
import hashlib
import json
import os
import sys
from datetime import datetime

from dotenv import dotenv_values

from config import ENV_DIR, ENV_FILE, IST, SESSION_FILE


class LoginNeeded(RuntimeError):
    pass


def creds():
    if not ENV_FILE.is_file():
        raise LoginNeeded(f"Missing {ENV_FILE}: copy env/.env.example to env/.env and fill it in")
    v = dotenv_values(ENV_FILE)
    key, secret = (v.get("KITE_API_KEY") or "").strip(), (v.get("KITE_API_SECRET") or "").strip()
    if not key or not secret or key.startswith("paste") or secret.startswith("paste"):
        raise LoginNeeded(f"KITE_API_KEY / KITE_API_SECRET not filled in {ENV_FILE}")
    return key, secret, (v.get("KITE_REQUEST_TOKEN") or "").strip()


def env_extra():
    """Non-Zerodha settings from env/.env (Telegram, CallMeBot), as a dict."""
    if not ENV_FILE.is_file():
        return {}
    v = dotenv_values(ENV_FILE)
    return {k: v[k] for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_PNL_BOT_TOKEN",
                              "TELEGRAM_PNL_CHAT_ID", "CALLMEBOT_TELEGRAM_USER") if v.get(k)}


def today():
    return datetime.now(IST).date().isoformat()


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _read_session():
    try:
        return json.loads(SESSION_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _save_session(data):
    ENV_DIR.mkdir(mode=0o700, exist_ok=True)
    old = os.umask(0o077)
    try:
        tmp = SESSION_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.chmod(0o600)
        tmp.replace(SESSION_FILE)
    finally:
        os.umask(old)


def exchange_request_token():
    """If env/.env has a request token we have not used yet, turn it into today's access token.
    Returns True if a new login happened."""
    from kiteconnect import KiteConnect
    key, secret, req = creds()
    if not req or req.startswith("paste"):
        return False
    if "request_token=" in req:          # whole address pasted
        from urllib.parse import parse_qs, urlparse
        req = parse_qs(urlparse(req).query).get("request_token", [""])[0]
    sess = _read_session()
    if sess.get("used_request_token") == _digest(req):
        return False                      # already used (request tokens work once)
    kite = KiteConnect(api_key=key, timeout=10)
    try:
        s = kite.generate_session(req, api_secret=secret)
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ in ("TokenException", "InputException"):
            _save_session({**sess, "used_request_token": _digest(req)})   # dead token: don't retry it
        else:
            raise LoginNeeded(f"Login failed ({type(e).__name__}); will retry") from None
        raise LoginNeeded(f"Zerodha refused the request token ({type(e).__name__}). "
                          "It is valid only for a few minutes and only once: log in again and paste the new one.")
    _save_session({"access_token": s["access_token"], "date": today(), "user_id": s.get("user_id"),
                   "used_request_token": _digest(req)})
    return True


def connect_existing():
    """Return (kite, api_key, access_token) for today, logging in from env/.env if needed.
    Raises LoginNeeded with a plain-English reason."""
    from kiteconnect import KiteConnect
    key, _, _ = creds()
    exchange_request_token()
    sess = _read_session()
    if sess.get("date") != today() or not sess.get("access_token"):
        raise LoginNeeded("No login for today yet: log in to Zerodha and paste the request token into env/.env")
    kite = KiteConnect(api_key=key, timeout=7)
    kite.set_access_token(sess["access_token"])
    try:
        kite.profile()
    except Exception as e:  # noqa: BLE001
        raise LoginNeeded(f"Today's login is no longer valid ({type(e).__name__}): log in again") from None
    return kite, key, sess["access_token"]


def main():
    from kiteconnect import KiteConnect
    key, _, _ = creds()
    if len(sys.argv) > 1 and sys.argv[1] == "url":
        print(KiteConnect(api_key=key).login_url())
        return 0
    try:
        new = exchange_request_token()
        kite, _, _ = connect_existing()
        print(("Logged in" if new else "Already logged in today") + f" as {kite.profile()['user_id']}.")
        return 0
    except LoginNeeded as e:
        print(e)
        print("Login link:", KiteConnect(api_key=key).login_url())
        return 1


if __name__ == "__main__":
    sys.exit(main())

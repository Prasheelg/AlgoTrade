"""Kotak Neo trading session: unattended TOTP + MPIN login and account reads.

Credentials come from .env: KOTAK_CONSUMER_KEY, KOTAK_MOBILE (+91...), KOTAK_UCC, KOTAK_MPIN and
KOTAK_TOTP_SECRET (the base32 secret behind the authenticator QR code), so the app can log in by itself.
Anyone who can read .env can trade the account. A session is kept for the day and renewed on failure.
Every process on the machine (the dashboard, the scanner, NR7 Trader) shares the one session (see SESSION_FILE).
This module never logs or prints a credential."""
import base64
import hashlib
import hmac
import json
import logging
import os
import sqlite3
import struct
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config, state

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
CREDENTIALS = ("KOTAK_CONSUMER_KEY", "KOTAK_MOBILE", "KOTAK_UCC", "KOTAK_MPIN", "KOTAK_TOTP_SECRET")

_session = {"client": None, "day": None, "name": None, "at": None, "how": None}
_login_lock = threading.Lock()   # one login at a time: threads starting together share it (Kotak answers a burst
                                 # of logins with 429 "too many requests")

# One Kotak session for every process on this machine (the dashboard, the scanner it starts, NR7 inside the
# dashboard, a CLI command). Each separate login made a new session, so the processes logged in in a burst at start
# (429) and then kept knocking each other's session out ("... failed; logging in again"). The day's session is kept
# in SESSION_DB, which is also the lock: a process that needs a login takes the database's write lock, and if another
# process has stored a session for today in the meantime it uses that one instead of logging in again.
# Not in signals.db, which is backed up to S3: these tokens trade the account until the day ends.
SESSION_FILE = ".kotak_session.db"
SESSION_FIELDS = ("view_token", "sid", "ucc", "edit_token", "edit_sid", "edit_rid", "data_center", "base_url",
                  "feed_url", "rt_url", "sfeed_websocket_url", "order_feed_url", "bearer_token")
SESSION_WAIT_SEC = 120           # how long a process waits for another one's login (a login takes a few seconds)


class BrokerError(RuntimeError):
    pass


def totp(secret: str, at: float | None = None, step: int = 30, digits: int = 6) -> str:
    """RFC 6238 time-based one-time password (SHA-1), as an authenticator app shows it."""
    key = base64.b32decode(secret.replace(" ", "").upper() + "=" * (-len(secret.replace(" ", "")) % 8))
    counter = int((time.time() if at is None else at) // step)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code % 10 ** digits).zfill(digits)


def missing_credentials() -> list[str]:
    return [name for name in CREDENTIALS if not getattr(config, name, "")]


def _is_empty(res: dict) -> bool:
    """Kotak reports an empty list as an error, in two forms:
    {'error': [{'code': 424, 'message': 'No holdings found ...'}]} and {'stCode': 5203, 'errMsg': 'No Data', ...}."""
    if str(res.get("stCode")) == "5203" or str(res.get("errMsg", "")).lower() == "no data":
        return True
    err = res.get("error") or res.get("Error")
    errs = err if isinstance(err, list) else [err]
    return bool(err) and all(isinstance(e, dict) and str(e.get("code")) == "424"
                             and str(e.get("message", "")).lower().startswith("no ") for e in errs)


def _check(res, step: str) -> dict:
    """The SDK returns error dicts instead of raising; turn them into BrokerError (without credentials)."""
    if not isinstance(res, dict):
        raise BrokerError(f"{step}: unexpected response {str(res)[:200]}")
    if _is_empty(res):
        return {"data": []}
    err = res.get("Error") or res.get("error") or res.get("Error Message")
    if err is None and str(res.get("stat", "")).lower() == "not_ok":
        err = res.get("errMsg") or res.get("emsg") or res.get("desc") or res
    if err is not None:
        raise BrokerError(f"{step} failed: {str(err)[:300]}")
    return res


NEEDS_LOGIN = "Not logged in to Kotak: log in on the dashboard with the code from your authenticator app"


def auto_login() -> bool:
    """The app can log in by itself (every Kotak detail, MPIN and TOTP secret included, is in .env)."""
    return not missing_credentials()


def _today():
    return datetime.now(IST).date()


def _token(client) -> str | None:
    return getattr(getattr(client, "configuration", None), "edit_token", None)


def login(force: bool = False):
    """Logged-in NeoAPI client for today: this process's, else the one another process stored today, else a new
    login. force (after a call was refused): a session newer than the one that was refused, else a new login."""
    today = _today()
    seen = _session["client"]
    if seen is not None and _session["day"] == today and not force:
        return seen
    with _login_lock:
        # Another thread logged in while this one waited (for force: a session newer than the one that failed)
        if _session["client"] is not None and _session["day"] == today and (not force or _session["client"] is not seen):
            return _session["client"]
        return _shared_login(today, refused=_token(seen) if force else None)


def manual_login(code: str, mpin: str | None = None) -> dict:
    """Log in with the 6-digit code from the authenticator app (and the MPIN, unless KOTAK_MPIN is set); the session
    is shared with the other processes like an automatic one."""
    code, mpin = str(code or "").strip(), str(mpin or "").strip() or config.KOTAK_MPIN
    if not (code.isdigit() and len(code) == 6):
        raise ValueError("The code is the 6 digits your authenticator app shows for Kotak")
    if not (mpin.isdigit() and 4 <= len(mpin) <= 6):
        raise ValueError("Enter your Kotak MPIN (or set KOTAK_MPIN in .env)")
    with _login_lock, _session_db() as con:
        _login(_today(), con, code, mpin, "dashboard")
    return session_info()


def logout() -> None:
    """Forget today's session here and for the other processes (the next call logs in again when it can)."""
    with _login_lock:
        client = _session["client"]
        _session.update(client=None, day=None, name=None, at=None, how=None)
        try:
            with _session_db() as con:
                con.execute("DELETE FROM session")
        except Exception:
            log.exception("Could not clear the shared Kotak session")
    if client is not None:
        try:
            client.logout()
        except Exception as exc:
            log.debug("Kotak logout call failed (%s)", exc)
    log.info("Kotak session closed")


def _drop(client) -> None:
    """Forget a session Kotak refused, here and (if it is still the stored one) for the other processes."""
    with _login_lock:
        if _session["client"] is client:
            _session.update(client=None, day=None, name=None, at=None, how=None)
        try:
            with _session_db() as con:
                row = con.execute("SELECT fields FROM session WHERE id = 1").fetchone()
                if row and json.loads(row[0]).get("edit_token") == _token(client):
                    con.execute("DELETE FROM session")
        except Exception:
            log.exception("Could not clear the shared Kotak session")


def session_info() -> dict:
    """This process's session as a dashboard shows it (no credentials)."""
    live = _session["client"] is not None and _session["day"] == _today()
    return {"logged_in": live, "name": _session["name"] if live else None, "since": _session["at"] if live else None,
            "how": _session["how"] if live else None}


@contextmanager
def _session_db():
    """The shared session's database, write-locked (BEGIN IMMEDIATE) until the block ends: one login at a time
    across processes."""
    path = config.DATA_DIR / SESSION_FILE
    con = sqlite3.connect(path, timeout=SESSION_WAIT_SEC, isolation_level=None)
    try:
        if os.name == "posix":
            os.chmod(path, 0o600)   # the tokens trade the account: readable by this user only
        con.execute("CREATE TABLE IF NOT EXISTS session (id INTEGER PRIMARY KEY CHECK (id = 1), day TEXT, "
                    "name TEXT, at TEXT, how TEXT, fields TEXT)")
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()


def _shared_login(today, refused: str | None):
    """Use the session another process stored today, unless it is the one just refused; else log in and store it."""
    with _session_db() as con:
        row = con.execute("SELECT day, name, at, how, fields FROM session WHERE id = 1").fetchone()
        if row and row[0] == str(today):
            fields = json.loads(row[4])
            if fields.get("edit_token") and fields["edit_token"] != refused:
                client = _client(fields)
                _session.update(client=client, day=today, name=row[1], at=row[2], how=row[3])
                log.info("Kotak session shared (%s, logged in %s)", row[1] or config.KOTAK_UCC, row[2])
                return client
        if not auto_login():
            raise BrokerError(f"Missing in .env: {', '.join(missing_credentials())}")
        return _login(today, con, totp(config.KOTAK_TOTP_SECRET), config.KOTAK_MPIN, "automatic")


def _client(fields: dict):
    """A NeoAPI client on a stored session (no network: the constructor and these fields make no calls)."""
    from neo_api_client import NeoAPI
    logging.getLogger("neo_api_client").setLevel(logging.CRITICAL)
    client = NeoAPI(consumer_key=config.KOTAK_CONSUMER_KEY, environment="prod")
    for k, v in fields.items():
        if k in SESSION_FIELDS:
            setattr(client.configuration, k, v)
    return client


def _login(today, con, code: str, mpin: str, how: str):
    """TOTP + MPIN login; the session goes to this process and, through con, to the others."""
    hard = [m for m in missing_credentials() if m not in ("KOTAK_MPIN", "KOTAK_TOTP_SECRET")]
    if hard:
        raise BrokerError(f"Missing in .env: {', '.join(hard)}")
    from neo_api_client import NeoAPI
    logging.getLogger("neo_api_client").setLevel(logging.CRITICAL)
    try:
        client = NeoAPI(consumer_key=config.KOTAK_CONSUMER_KEY, environment="prod")
        view = _check(client.totp_login(mobile_number=config.KOTAK_MOBILE, ucc=config.KOTAK_UCC, totp=code),
                      "TOTP login")
        _check(client.totp_validate(mpin=mpin), "MPIN validation")
    except Exception as exc:
        _login_result(str(exc)[:300])
        raise BrokerError(str(exc)) if not isinstance(exc, BrokerError) else exc
    data = view.get("data") or {}
    at = datetime.now().isoformat(timespec="seconds")
    _session.update(client=client, day=today, name=data.get("greetingName"), at=at, how=how)
    cfg = getattr(client, "configuration", None)
    fields = {k: getattr(cfg, k) for k in SESSION_FIELDS if isinstance(getattr(cfg, k, None), str)}
    con.execute("INSERT OR REPLACE INTO session (id, day, name, at, how, fields) VALUES (1, ?, ?, ?, ?, ?)",
                (str(today), _session["name"], at, how, json.dumps(fields)))
    _login_result(None)
    log.info("Kotak login OK (%s, %s)", _session["name"] or config.KOTAK_UCC, how)
    return client


LOGIN_KEY = "kotak_login"


def _login_result(error: str | None) -> None:
    """Remember the last login attempt (shared with the other process) for the health check."""
    try:
        state.set_setting(LOGIN_KEY, {"ok": error is None, "error": error})
    except Exception:
        log.exception("Could not record the Kotak login result")


def login_status() -> dict:
    st, at = state.get_setting(LOGIN_KEY, {"ok": True, "error": None})
    return {**st, "at": at}


ORDER_METHODS = ("place_order", "modify_order", "cancel_order")


def _auth_error(msg: str) -> bool:
    """A refusal at the login / permission check, before anything is executed."""
    m = msg.lower()
    return any(k in m for k in ("unauthori", "authenticat", "2fa", "invalid session", "session expired",
                                 "token expired", "invalid token"))


def public_ip() -> str | None:
    """This PC's IP as Kotak sees it (the one to register for API orders)."""
    try:
        data = (login().whatsmyip() or {}).get("data") or []
        return data[0].get("ip") if data else None
    except Exception:
        return None


def call(method: str, **kw):
    """Call a logged-in SDK method; on failure log in again once and retry.
    Order calls (place / modify / cancel) are retried only after an authentication refusal, which happens before
    anything executes; after any other failure (timeout, server error) the order may have gone through, so a
    retry could duplicate it."""
    for attempt in (1, 2):
        client = login(force=attempt == 2)
        try:
            return _check(getattr(client, method)(**kw), method)
        except BrokerError as exc:
            auth = _auth_error(str(exc))
            if not auto_login():   # a session from a dashboard login (no TOTP secret): it can't log in again by itself
                if auth:
                    _drop(client)
                    raise BrokerError(f"{exc}. The Kotak session has lapsed: log in again on the dashboard.") from exc
                raise
            if attempt == 2 or (method in ORDER_METHODS and not auth):
                if method in ORDER_METHODS and auth:
                    ip = public_ip()
                    raise BrokerError(
                        f"{exc}. Kotak accepted the login but refused order access. Usually this means this PC's "
                        f"internet IP{f' ({ip})' if ip else ''} isn't registered for Kotak Trade API orders, or the "
                        "F&O segment isn't active (option orders). Register the IP / activate the segment in Kotak, "
                        "then try again.") from exc
                raise
            log.warning("Kotak %s failed (%s); logging in again", method, str(exc)[:200])


TRADING_KEY = "trading_enabled"


def trading_status() -> dict:
    """The auto-trade switch (shared with the scanner through signals.db; off until switched on) and its limits."""
    st, changed_at = state.get_setting(TRADING_KEY, {"enabled": False})
    return {"enabled": bool(st.get("enabled")), "changed_at": changed_at, "changed_by": st.get("by"),
            "account": st.get("account"), "credentials": not missing_credentials(),
            "limits": {"max_order_value": config.MAX_ORDER_VALUE}}


def trading_enabled() -> bool:
    """Checked before every order: a switch-off takes effect on the next order, even mid-loop."""
    return trading_status()["enabled"]


def set_trading(enabled: bool, by: str) -> dict:
    """Switch automatic trading on or off. Switching on first proves the Kotak login works."""
    account_name = None
    if enabled:
        login(force=True)   # raises BrokerError if credentials are missing or wrong
        account_name = f"{_session['name'] or ''} ({config.KOTAK_UCC})".strip()
    state.set_setting(TRADING_KEY, {"enabled": bool(enabled), "by": by, "account": account_name})
    log.warning("Automatic trading %s by %s", "ENABLED" if enabled else "disabled", by)
    return trading_status()


def account() -> dict:
    """Read-only snapshot: funds, holdings, positions and today's order book (raw API responses)."""
    login()
    return {"name": _session["name"], "limits": call("limits"), "holdings": call("holdings"),
            "positions": call("positions"), "orders": call("order_report")}

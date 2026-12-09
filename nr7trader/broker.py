"""Kotak Neo for NR7 Trader: AlgoTrade's one Kotak session (algotrade/broker.py), its Auto-trade switch and funds.

The session, its login and logged-in calls are AlgoTrade's: NR7 runs in AlgoTrade's dashboard process and shares the
session with it and with the scanner, so the account is logged in once a day instead of once per app (separate logins
knocked each other's session out). Two ways to log in (KOTAK_CONSUMER_KEY, KOTAK_MOBILE and KOTAK_UCC always needed):
- Automatic: with KOTAK_MPIN and KOTAK_TOTP_SECRET in .env, as AlgoTrade does.
- From this dashboard: the 6-digit code from the authenticator app (and the MPIN, unless it is in .env).
NR7's Auto-trade switch stays its own (data/nr7/nr7.db). This module never logs or prints a credential."""
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from algotrade import broker as shared

from . import config, state

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
REQUIRED = ("KOTAK_CONSUMER_KEY", "KOTAK_MOBILE", "KOTAK_UCC")
NEEDS_LOGIN = shared.NEEDS_LOGIN

BrokerError = shared.BrokerError
totp = shared.totp
public_ip = shared.public_ip
_check = shared._check
_auth_error = shared._auth_error
ORDER_METHODS = shared.ORDER_METHODS


def missing_credentials() -> list[str]:
    """What .env lacks for any login at all."""
    return [name for name in REQUIRED if not getattr(shared.config, name, "")]


def auto_login() -> bool:
    """The app can log in by itself (MPIN and TOTP secret in .env)."""
    return shared.auto_login()


def login(force: bool = False):
    """The shared logged-in NeoAPI client for today. Logs in by itself when it can; otherwise uses today's session
    if one was made (here or by AlgoTrade), else raises BrokerError(NEEDS_LOGIN) until you log in on the dashboard."""
    try:
        return shared.login(force=force)
    except BrokerError as exc:
        if missing_credentials() or not str(exc).startswith("Missing in .env"):
            raise
        _nag()
        raise BrokerError(NEEDS_LOGIN) from exc


def manual_login(code: str, mpin: str | None = None) -> dict:
    """Log in with the 6-digit code from the authenticator app (and the MPIN, unless KOTAK_MPIN is set)."""
    if missing_credentials():
        raise BrokerError(f"Missing in .env: {', '.join(missing_credentials())}")
    shared.manual_login(code, mpin)
    return status()


def logout() -> dict:
    """Close the shared session (AlgoTrade logs in again by itself when it needs to)."""
    shared.logout()
    return status()


def call(method: str, **kw):
    """A logged-in SDK call on the shared session (see algotrade.broker.call: one retry after a login, orders only
    after an authentication refusal)."""
    try:
        return shared.call(method, **kw)
    except BrokerError as exc:
        if str(exc).startswith("Missing in .env") and not missing_credentials():
            _nag()
            raise BrokerError(NEEDS_LOGIN) from exc
        raise


LOGIN_KEY = shared.LOGIN_KEY
NAG_KEY = "kotak_login_nag"


def _nag() -> None:
    """Once a trading day: Auto-trade is on but there is no session and the app can't log in by itself."""
    try:
        now = datetime.now(IST)
        if not trading_enabled() or now.weekday() >= 5 or state.get_setting(NAG_KEY, None)[0] == str(now.date()):
            return
        state.set_setting(NAG_KEY, str(now.date()))
        from . import telegram_bot
        telegram_bot.send_message("🔑 <b>NR7 Trader</b>: Auto-trade is on but Kotak isn't logged in. Open the "
                                  "dashboard and log in with the code from your authenticator app.")
    except Exception:
        log.exception("Kotak login reminder failed")


def status() -> dict:
    """The session as the dashboard shows it (no credentials)."""
    last = shared.login_status()
    s = shared.session_info()
    return {**s, "ucc": config.KOTAK_UCC or None, "auto_login": auto_login(), "mpin_saved": bool(config.KOTAK_MPIN),
            "missing": missing_credentials(), "last_error": None if last.get("ok") else last.get("error"),
            "last_attempt": last.get("at")}


TRADING_KEY = "trading_enabled"


def trading_status() -> dict:
    """The Auto-trade switch (off until switched on)."""
    st, changed_at = state.get_setting(TRADING_KEY, {"enabled": False})
    return {"enabled": bool(st.get("enabled")), "changed_at": changed_at, "changed_by": st.get("by"),
            "account": st.get("account"), "credentials": not missing_credentials()}


def trading_enabled() -> bool:
    """Checked before every order: a switch-off takes effect on the next order, even mid-loop."""
    return trading_status()["enabled"]


def set_trading(enabled: bool, by: str) -> dict:
    """Switch automatic trading on or off. Switching on first proves the Kotak login works."""
    account_name = None
    if enabled:
        login(force=auto_login())   # raises BrokerError when there is no working session
        account_name = f"{shared.session_info()['name'] or ''} ({config.KOTAK_UCC})".strip()
    state.set_setting(TRADING_KEY, {"enabled": bool(enabled), "by": by, "account": account_name})
    log.warning("Automatic trading %s by %s", "ENABLED" if enabled else "disabled", by)
    return trading_status()


def _num(row: dict, *names):
    for n in names:
        v = row.get(n)
        if v not in (None, ""):
            try:
                return float(v)
            except (TypeError, ValueError):
                continue
    return None


def funds() -> dict:
    """Cash available and margin used, from Kotak's limits."""
    lim = call("limits")
    return {"available": _num(lim, "Net"), "margin_used": _num(lim, "MarginUsed", "MarginUsedPrsnt"),
            "collateral": _num(lim, "CollateralValue", "Collateral")}

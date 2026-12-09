"""Configuration, from the environment / AlgoTrade's .env (NR7 Trader runs inside AlgoTrade's dashboard)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _get(name: str, default: str) -> str:
    # strip inline comments like "1.0   # comment"
    return os.getenv(name, default).split("#")[0].strip()


def _on(name: str, default: str) -> bool:
    return _get(name, default).lower() in ("1", "true", "yes")


TELEGRAM_BOT_TOKEN = _get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = _get("TELEGRAM_CHAT_ID", "")

# Kotak Neo Trade API (Neo app > More > Trade API). The consumer key alone gives quotes and the contract lists.
KOTAK_CONSUMER_KEY = _get("KOTAK_CONSUMER_KEY", "")
KOTAK_MOBILE = _get("KOTAK_MOBILE", "")             # registered mobile with country code, e.g. +919876543210
KOTAK_UCC = _get("KOTAK_UCC", "")                   # client code (Neo app > Profile)
# Optional: with both set the app logs in by itself (and again whenever the session lapses). Without them you log
# in on the dashboard with the 6-digit code from your authenticator app (and the MPIN, if it isn't here).
KOTAK_MPIN = _get("KOTAK_MPIN", "")
KOTAK_TOTP_SECRET = _get("KOTAK_TOTP_SECRET", "")   # base32 secret behind the TOTP QR code

# Dashboard: its own page and port, served from AlgoTrade's dashboard process (on AlgoTrade's host unless NR7_HOST
# is set). NR7=false leaves it out.
ENABLED = _on("NR7", "true")
HOST = _get("NR7_HOST", "")
PORT = int(_get("NR7_PORT", "8060"))
DASHBOARD_PIN = _get("DASHBOARD_PIN", "")           # other devices log in with it; empty = only this PC
# Cloudflare Access in front of a Cloudflare Tunnel: a logged-in device whose request carries a valid Access token
# for one of these emails may trade, like one on Tailscale. Empty = Cloudflare visitors can only look.
CF_ACCESS_TEAM_DOMAIN = _get("CF_ACCESS_TEAM_DOMAIN", "").strip().removeprefix("https://").rstrip("/")
CF_ACCESS_AUD = [a.strip() for a in _get("CF_ACCESS_AUD", "").split(",") if a.strip()]
CF_ACCESS_EMAILS = [e.strip().lower() for e in _get("CF_ACCESS_EMAILS", "").split(",") if e.strip()]

# Sizing (shown lots and the risk budget): RISK_PER_TRADE_PCT of CAPITAL at risk per trade
CAPITAL = float(_get("CAPITAL", "100000"))
RISK_PER_TRADE_PCT = float(_get("RISK_PER_TRADE_PCT", "1.0"))

# Auto-trade (real orders): in-the-money monthly options on these indices, this many lots a trade, the monthly
# expiry at least this many calendar days away
NR7_AUTO_INDICES = [s.strip().upper() for s in _get("NR7_AUTO_INDICES", "NIFTY,BANKNIFTY").split(",") if s.strip()]
NR7_AUTO_LOTS = int(_get("NR7_AUTO_LOTS", "1"))
NR7_OPTION_MIN_DAYS = int(_get("NR7_OPTION_MIN_DAYS", "14"))
# SEBI: no market orders via the API. Orders go in as limits this % past the ask (buy) / bid (sell).
OPTION_PROTECTION_PCT = float(_get("OPTION_PROTECTION_PCT", "5.0"))
OPTIONS_MAX_SPREAD_PCT = float(_get("OPTIONS_MAX_SPREAD_PCT", "5"))   # no buy while the bid-ask spread is wider

DATA_DIR = ROOT / "data" / "nr7"   # its own folder: its .web_secret and files apart from AlgoTrade's
DATA_DIR.mkdir(parents=True, exist_ok=True)
STATE_DB = DATA_DIR / "nr7.db"

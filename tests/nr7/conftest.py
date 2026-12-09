"""Test harness: .env is never read, the network is blocked, every test gets its own database."""
import os

import dotenv

dotenv.load_dotenv = lambda *a, **k: False   # .env (real credentials) is never read
for _k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "KOTAK_CONSUMER_KEY", "KOTAK_MOBILE", "KOTAK_UCC", "KOTAK_MPIN",
           "KOTAK_TOTP_SECRET", "DASHBOARD_PIN"):
    os.environ[_k] = ""
for _k in ("CAPITAL", "RISK_PER_TRADE_PCT", "NR7_AUTO_INDICES", "NR7_AUTO_LOTS", "NR7_OPTION_MIN_DAYS"):
    os.environ.pop(_k, None)

import socket  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
import requests  # noqa: E402
import yfinance  # noqa: E402

from nr7trader import config, telegram_bot  # noqa: E402

assert config.TELEGRAM_BOT_TOKEN == "" and config.KOTAK_CONSUMER_KEY == ""
_TMP = Path(tempfile.mkdtemp(prefix="nr7trader-tests-"))
config.STATE_DB, config.DATA_DIR = _TMP / "nr7.db", _TMP


def _no_network(*a, **k):
    raise RuntimeError("network blocked in tests")


def _unexpected_telegram(*a, **k):
    pytest.fail(f"unexpected Telegram send: {a!r} {k!r}")


@pytest.fixture(autouse=True)
def _nr7_isolation(monkeypatch, tmp_path):
    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    monkeypatch.setattr(yfinance, "download", _no_network)
    monkeypatch.setattr(requests.Session, "request", _no_network)
    monkeypatch.setattr(telegram_bot, "send_message", _unexpected_telegram)
    monkeypatch.setattr(config, "STATE_DB", tmp_path / "nr7.db")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    for k, v in dict(CAPITAL=100000.0, RISK_PER_TRADE_PCT=1.0, TELEGRAM_BOT_TOKEN="", TELEGRAM_CHAT_ID="",
                     KOTAK_CONSUMER_KEY="", KOTAK_MOBILE="", KOTAK_UCC="", KOTAK_MPIN="", KOTAK_TOTP_SECRET="",
                     DASHBOARD_PIN="").items():
        monkeypatch.setattr(config, k, v)
    # the shared Kotak session (algotrade.broker) is reset by the root conftest
    yield

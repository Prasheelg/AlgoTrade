"""The dashboard's NR7 tab: AlgoTrade's dashboard serves NR7's page at /nr7/, guarded by NR7's own gate, which
takes a dashboard login as its own."""
import pytest

from algotrade import access as dashboard_access
from algotrade import config as dashboard_config
from algotrade import telegram_bot as dashboard_telegram
from algotrade import web as dashboard
from nr7trader import config, telegram_bot
from nr7trader import web as nr7web

from .nr7_helpers import Recorder

LAN = "192.168.1.20"
PIN = "246810"


@pytest.fixture
def c(monkeypatch):
    monkeypatch.setattr(dashboard.app, "wsgi_app", dashboard.app.wsgi_app)   # undone after the test
    monkeypatch.setattr(nr7web, "start", lambda host="127.0.0.1": True)
    for cfg in (config, dashboard_config):
        monkeypatch.setattr(cfg, "DASHBOARD_PIN", PIN)
    monkeypatch.setattr(dashboard_access, "_fails", {"n": 0, "until": 0.0})
    monkeypatch.setattr(dashboard_telegram, "send_message", Recorder(True))
    monkeypatch.setattr(telegram_bot, "send_message", Recorder(True))
    assert dashboard.mount_nr7()
    return dashboard.app.test_client()


def get(c, path, addr=LAN):
    return c.get(path, environ_base={"REMOTE_ADDR": addr})


def test_this_pc_opens_the_nr7_tab(c):
    r = get(c, "/nr7/", addr="127.0.0.1")
    assert r.status_code == 200 and b"NR7" in r.data
    st = get(c, "/nr7/api/status", addr="127.0.0.1").get_json()
    assert "kotak" in st and st["access"]["local"] is True


def test_bare_path_goes_to_the_slash(c):
    r = get(c, "/nr7", addr="127.0.0.1")
    assert r.status_code in (301, 302, 308) and r.headers["Location"].endswith("/nr7/")


def test_page_uses_relative_urls(c):
    page = get(c, "/nr7/", addr="127.0.0.1").get_data(as_text=True)
    assert '"/api/' not in page and '`/api/' not in page and '"api/status' in page


def test_another_device_needs_a_login_and_stays_inside_nr7(c):
    assert get(c, "/nr7/api/status").status_code == 401
    r = get(c, "/nr7/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/nr7/login")


def test_a_dashboard_login_opens_the_nr7_tab(c):
    assert c.post("/api/login", json={"pin": PIN}, environ_base={"REMOTE_ADDR": LAN}).status_code == 200
    assert get(c, "/nr7/api/status").status_code == 200
    assert get(c, "/api/trading").status_code == 200          # and the dashboard's own login still works


def test_a_dashboard_login_with_an_old_pin_is_refused(c, monkeypatch):
    c.post("/api/login", json={"pin": PIN}, environ_base={"REMOTE_ADDR": LAN})
    for cfg in (config, dashboard_config):
        monkeypatch.setattr(cfg, "DASHBOARD_PIN", "135790")     # PIN changed: every device logs in again
    assert get(c, "/nr7/api/status").status_code == 401


def test_nr7_login_uses_its_own_cookie(c):
    r = c.post("/nr7/api/login", json={"pin": PIN}, environ_base={"REMOTE_ADDR": LAN})
    assert r.status_code == 200 and "nr7_session=" in r.headers.get("Set-Cookie", "")
    assert get(c, "/nr7/api/status").status_code == 200
    assert get(c, "/api/trading").status_code == 401         # an NR7 login is not a dashboard login


def test_without_nr7_the_tab_says_so(monkeypatch):
    monkeypatch.setattr(dashboard.app, "wsgi_app", dashboard.app.wsgi_app)
    monkeypatch.setattr(nr7web, "start", lambda host="127.0.0.1": False)
    assert not dashboard.mount_nr7()
    r = dashboard.app.test_client().get("/nr7/", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert r.status_code == 200 and b"isn't running" in r.data


def test_the_dashboard_has_an_nr7_view():
    page = (dashboard.STATIC / "index.html").read_text(encoding="utf-8")
    assert 'data-view="nr7"' in page and 'id="nr7Frame"' in page and 'f.src = "/nr7/"' in page

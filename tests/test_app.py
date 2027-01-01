from pathlib import Path

import streamlit as st
from streamlit.testing.v1 import AppTest

from src import config

APP = str(Path(__file__).resolve().parent.parent / "app.py")
SCREENS = ["2 · Processing monitor", "3 · Dashboard", "4 · Investigation", "5 · Audit history", "1 · Inbox and upload"]


def click(at, label):
    next(b for b in at.button if b.label == label).click().run()


def test_scenario_runs_on_the_monitor_and_every_screen_renders():
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=90).run()
    next(b for b in at.button if (b.key or "").startswith("Edge case 1")).click().run()
    assert not at.exception
    assert at.sidebar.radio[0].value == "2 · Processing monitor"
    assert len(at.success) >= 2 and len(at.warning) >= 1
    for screen in SCREENS:
        at.sidebar.radio[0].set_value(screen).run()
        assert not at.exception, screen


def test_fresh_deployment_has_history_and_reset_can_be_locked(monkeypatch):
    st.cache_resource.clear()
    config.DB_PATH.unlink()
    monkeypatch.setenv("ADMIN_PASSWORD", "secret")
    at = AppTest.from_file(APP, default_timeout=90).run()
    at.sidebar.radio[0].set_value("3 · Dashboard").run()
    assert not at.exception and at.metric[0].value == "6"
    assert not [b for b in at.button if b.label.startswith("Reset")]


def test_missing_gemini_key_shows_streamlit_cloud_setup(monkeypatch):
    st.cache_resource.clear()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    at = AppTest.from_file(APP, default_timeout=90).run()
    at.sidebar.selectbox[0].set_value("gemini").run()

    assert not at.exception
    assert any("Settings → Secrets" in message.value for message in at.warning)


def test_several_inbox_emails_can_be_processed_as_a_batch():
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=90).run()
    options = at.multiselect[0].options
    at.multiselect[0].set_value(options[:2]).run()
    click(at, "Process 2 selected attachment(s)")
    assert not at.exception and at.sidebar.radio[0].value == "2 · Processing monitor"
    assert len(at.success) == 2


def test_investigating_a_duplicate_shows_both_records_without_error():
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=90).run()
    next(b for b in at.button if (b.key or "").startswith("Edge case 3")).click().run()
    at.sidebar.radio[0].set_value("4 · Investigation").run()
    assert not at.exception
    assert any("Previously processed" in m.value for m in at.markdown)

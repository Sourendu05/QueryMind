"""The web page, run without a browser. Its API calls go to the app in this process."""

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from tests.helpers import client


@pytest.fixture(autouse=True)
def local_api(monkeypatch):
    def request(method, url, headers=None, timeout=None, **options):
        return client.request(method, url.replace("http://localhost:8000", ""),
                              headers=headers, **options)

    monkeypatch.delenv("API_URL", raising=False)
    monkeypatch.setattr(httpx, "request", request)


def start() -> AppTest:
    return AppTest.from_file("../ui/dashboard.py", default_timeout=60).run()


def sign_in(key: str) -> AppTest:
    page = start()
    page.text_input[0].input(key)
    return page.button[0].click().run()


def open_page(page: AppTest, name: str) -> AppTest:
    return page.sidebar.radio[0].set_value(name).run()


def click(page: AppTest, label: str) -> AppTest:
    return next(b for b in page.button if b.label == label).click().run()


def test_nothing_but_sign_in_until_the_key_is_accepted():
    for page in (start(), sign_in("wrong-key"), sign_in("clé")):
        assert [b.label for b in page.button] == ["Sign in"]
        assert not page.sidebar.radio
    assert "not accepted" in sign_in("wrong-key").error[0].value


def test_viewer_cannot_approve_and_approver_sees_the_exact_sql():
    page = click(sign_in("test-viewer"), "Investigate")
    assert any(text.value.startswith("Unavailable: no standby") for text in page.text)
    case_id = page.session_state.case_id
    page = open_page(page, "Proposal")
    assert "CREATE INDEX qm_idx_orders_customer_id" in page.code[1].value
    assert "Approve" not in [b.label for b in page.button]

    page = sign_in("test-approver")
    page.session_state.case_id = case_id
    page = click(open_page(page, "Proposal"), "Reject")
    assert not page.exception
    assert "saved" in page.success[0].value


def test_every_page_opens_and_the_sql_box_reads_but_never_drops():
    page = sign_in("test-approver")
    for name in ["Investigate", "Databases", "Proposal", "Results", "Demo controls", "Audit and metrics"]:
        page = open_page(page, name)
        assert not page.exception and not page.error, name
    page = click(page, "Load top queries and index usage")
    assert not page.exception and not page.error
    page = click(open_page(page, "Demo controls"), "Run SQL")
    assert "5 rows" in page.success[0].value
    page.text_area[0].input("DROP TABLE orders")
    page = click(page, "Run SQL")
    assert "safety policy" in page.error[0].value


def test_the_demo_and_connection_buttons_answer():
    page = open_page(sign_in("test-approver"), "Demo controls")
    for label, expected in [("Lock", "is now waiting"), ("Release", "Released"),
                            ("Reset", "Reset done")]:
        page = click(page, label)
        assert expected in page.success[0].value, label
    page = click(open_page(page, "Demo controls"), "Run it")
    assert "Done:" in page.success[0].value
    page = open_page(page, "Databases")
    assert "Connected in" in page.success[0].value
    page = click(page, "Check the logins")
    assert not page.exception and not page.error

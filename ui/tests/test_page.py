"""The web page in a real browser, against the real API with the offline model."""

import re

import pytest
from playwright.sync_api import Page, expect, sync_playwright

URL = "http://test-ui:8501"
VIEWER, APPROVER = "test-viewer", "test-approver"
PAGES = ["Case", "Ask your data", "Databases", "Demo", "Audit"]
expect.set_options(timeout=30_000)


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as play:
        yield play.chromium.launch()


@pytest.fixture
def page(browser):
    """A fresh browser window. Any script error or blocked file fails the test."""
    window = browser.new_context()
    page = window.new_page()
    problems = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("console", lambda line: problems.append(line.text) if line.type == "error"
            and "Failed to load resource" not in line.text else None)  # refusals, tested below
    page.goto(URL)
    yield page
    page.unroute_all(behavior="ignoreErrors")  # a request may still be on its way
    window.close()
    assert not problems


def sign_in(page: Page, key: str) -> None:
    page.get_by_label("Access key").fill(key)
    page.get_by_role("button", name="Sign in").click()


def open_page(page: Page, name: str) -> None:
    menu = page.get_by_role("button", name="Menu", exact=True)
    if menu.is_visible():  # on a phone
        menu.click()
    page.get_by_role("navigation", name="Pages").get_by_role("link", name=name).click()


def press(page: Page, name: str) -> None:
    page.get_by_role("button", name=name, exact=True).click()


def reset(page: Page) -> None:
    open_page(page, "Demo")
    press(page, "Reset")
    expect(page.get_by_text("Reset done")).to_be_visible()


def case_id(page: Page) -> str:
    page.wait_for_url("**/#/case/*-*")
    return page.url.rsplit("/", 1)[1]


def in_list(page: Page, case: str):
    """The line of a case under "Earlier cases"."""
    return page.locator(f"aside a[href='#/case/{case}']")


def investigate(page: Page, question: str) -> None:
    open_page(page, "Case")
    page.get_by_label("What is wrong with shopdb?").fill(question)
    press(page, "Investigate")


def test_nothing_but_sign_in_until_the_key_is_accepted(page):
    for key in ("wrong-key", "clé"):
        sign_in(page, key)
        expect(page.get_by_role("alert")).to_contain_text("not accepted")
        expect(page.get_by_role("navigation")).to_have_count(0)
        expect(page.get_by_role("button")).to_have_count(1)
    sign_in(page, VIEWER)
    expect(page.get_by_role("navigation")).to_be_visible()


def test_the_key_is_kept_in_memory_only(page):
    sign_in(page, VIEWER)
    expect(page.get_by_role("navigation")).to_be_visible()
    assert page.evaluate("localStorage.length + sessionStorage.length") == 0
    assert page.context.cookies() == [] and VIEWER not in page.url
    page.reload()
    expect(page.get_by_label("Access key")).to_be_visible()


def test_a_key_that_stops_working_signs_out(page):
    sign_in(page, VIEWER)
    expect(page.get_by_role("navigation")).to_be_visible()
    page.route("**/api/metrics", lambda route: route.fulfill(status=401, json={}))
    open_page(page, "Audit")
    expect(page.get_by_text("You were signed out")).to_be_visible()


def test_viewer_cannot_approve_and_approver_sees_the_exact_sql(page):
    sign_in(page, APPROVER)
    reset(page)
    press(page, "Sign out (approver)")
    sign_in(page, VIEWER)
    investigate(page, "Finding a customer's orders is slow")
    sql = page.get_by_text(re.compile("^CREATE INDEX qm_idx_orders_customer_id"))
    expect(sql).to_be_visible()
    expect(page.get_by_text("Only the approver key can approve")).to_be_visible()
    expect(page.get_by_role("button", name="Approve and measure")).to_have_count(0)

    # The address keeps the case, so the approver lands on the same one.
    press(page, "Sign out (viewer)")
    sign_in(page, APPROVER)
    expect(sql).to_be_visible()
    expect(page.get_by_text(re.compile(r"DROP INDEX qm_idx_orders_customer_id"))).to_be_visible()
    expect(page.get_by_text(re.compile(r"^(10:00|9:\d\d)$"))).to_be_visible()
    page.get_by_role("button", name="Approve and measure").dblclick()
    expect(page.get_by_role("heading", name=re.compile(r"Fixed: the query is [\d.]+% faster"))).to_be_visible()
    expect(page.get_by_text("Same results as before: yes")).to_be_visible()
    expect(page.get_by_text("Ran the fix")).to_have_count(1)
    reset(page)


def test_reject_changes_nothing(page):
    sign_in(page, APPROVER)
    reset(page)
    investigate(page, "Finding a customer's orders is slow")
    press(page, "Reject")
    expect(page.get_by_role("heading", name="This fix was rejected. Nothing was changed")).to_be_visible()
    expect(page.get_by_text("Ran the fix")).to_have_count(0)
    expect(in_list(page, case_id(page))).to_contain_text("Rejected")


def test_one_box_takes_a_question_or_a_select_and_never_changes_anything(page):
    asked = []
    page.on("request", lambda request: asked.append(request.url.rsplit("/api", 1)[-1])
            if request.method == "POST" else None)
    sign_in(page, VIEWER)
    open_page(page, "Ask your data")
    box = page.get_by_label("Question or SELECT for shopdb")
    press(page, "Ask")
    expect(page.get_by_text("Understood as:")).to_be_visible()
    expect(page.get_by_text(re.compile(r'^SELECT "public"."orders"."status", count'))).to_be_visible()
    expect(page.get_by_text(re.compile(r"^\d rows · Database [\d.,]+ ms · AI model \d+ ms$"))).to_be_visible()

    box.fill("SELECT * FROM orders LIMIT 5")
    press(page, "Run SELECT")
    expect(page.get_by_text(re.compile(r"^5 rows · Database [\d.,]+ ms$"))).to_be_visible()
    assert asked == ["/ask-data", "/sql"]

    page.get_by_role("button", name="DROP TABLE orders").click()  # fills the box, runs nothing
    press(page, "Ask")
    expect(page.get_by_role("alert")).to_contain_text("Refused: this asks to add, change or delete")
    box.fill("What is the weather?")
    press(page, "Ask")
    expect(page.get_by_text("Can't be answered:")).to_be_visible()


def test_a_question_that_starts_like_sql_can_still_be_asked(page):
    sign_in(page, VIEWER)
    open_page(page, "Ask your data")
    page.get_by_label("Question or SELECT for shopdb").fill("With which status are how many orders?")
    press(page, "Run SELECT")
    expect(page.get_by_role("alert")).to_contain_text("could not run it")
    press(page, "Ask this as a question")
    expect(page.get_by_text("Understood as:")).to_be_visible()


def test_the_demo_buttons_answer_and_a_lock_names_both_sessions(page):
    sign_in(page, APPROVER)
    reset(page)
    press(page, "Run it")
    expect(page.get_by_text(re.compile(r"Done: .* takes [\d.]+ ms"))).to_be_visible()
    expect(page.get_by_role("button", name="Release")).to_be_disabled()
    press(page, "Lock")
    expect(page.get_by_text(re.compile(r"Locked: session \d+ waits for session \d+"))).to_be_visible()
    expect(page.get_by_role("button", name="Lock", exact=True)).to_be_disabled()
    investigate(page, "Updating an order hangs")
    expect(page.get_by_role("heading", name=re.compile(r"Session \d+ is stuck waiting for session \d+"))).to_be_visible()
    expect(page.get_by_role("button", name="Approve and measure")).to_have_count(0)
    open_page(page, "Demo")
    press(page, "Release")
    expect(page.get_by_text("Released.")).to_be_visible()
    expect(page.get_by_text("Nothing is locked")).to_be_visible()


def test_choosing_a_database_closes_the_case_and_never_switches_by_itself(page):
    sign_in(page, APPROVER)
    investigate(page, "Finding a customer's orders is slow")
    expect(page.get_by_text("Asked about shopdb")).to_be_visible()
    menu = page.get_by_label("Database", exact=True)
    expect(menu.get_by_role("option")).to_have_text(["shopdb (ask)", "copy (watch)", "gone (not connected)"])
    expect(menu.get_by_role("option", name="gone")).to_be_disabled()
    menu.select_option("copy")
    question = page.get_by_label("What is wrong with copy?")
    expect(question).to_have_value("")  # the lab's example is not offered here
    expect(page.get_by_text("are sent to the AI model")).to_be_visible()
    open_page(page, "Demo")
    expect(page.get_by_text("The demo buttons only work on shopdb")).to_be_visible()
    expect(page.get_by_role("button", name="Lock", exact=True)).to_have_count(0)
    open_page(page, "Ask your data")
    expect(page.get_by_role("button", name="Ask", exact=True)).to_be_visible()

    # Its connection breaks: it stays chosen, so no question goes to the wrong database.
    def broken(route):
        rows = route.fetch().json()
        for row in rows:
            if row["name"] == "copy":
                row |= {"connected": False, "problem": "cannot connect"}
        route.fulfill(json=rows)

    page.route("**/api/databases", broken)
    open_page(page, "Databases")
    expect(page.get_by_text(re.compile(r"^checked \d+ s ago$")).last).to_be_visible()
    press(page, "Check again")
    expect(page.get_by_text("Not connected", exact=True)).to_have_count(2)
    expect(menu).to_have_value("copy")
    expect(menu.locator("option:checked")).to_have_text("copy (not connected)")


def test_auto_can_be_switched_on_and_stopped(page):
    sign_in(page, APPROVER)
    open_page(page, "Databases")
    press(page, "Change this")
    page.get_by_label("Auto: fix without asking").check()
    # Only a fix that nothing here needs, so the agent cannot change the lab meanwhile.
    for fix in ("Create a missing index", "Refresh old statistics", "Clean up dead rows"):
        page.get_by_label(fix).uncheck()
    press(page, "Save")
    expect(page.get_by_text("Auto is on.")).to_be_visible()
    expect(page.get_by_text("Allowed: Rebuild a broken index. At most 3 a day")).to_be_visible()
    press(page, "Stop Auto now")
    expect(page.get_by_text("Auto stopped on: copy.")).to_be_visible()
    expect(page.get_by_text("Auto is on.")).to_have_count(0)
    expect(page.get_by_text("Note: stopped by a person")).to_be_visible()


def test_a_viewer_cannot_change_what_the_agent_may_do(page):
    sign_in(page, VIEWER)
    open_page(page, "Databases")
    expect(page.get_by_text("Connected", exact=True)).to_have_count(2)
    expect(page.get_by_role("button", name="Change this")).to_have_count(0)


def test_an_unreachable_model_is_named_as_the_reason(page):
    def failed(route):
        reply = route.fetch()
        route.fulfill(json=reply.json() | {
            "status": "escalated", "working": False, "expires_at": None, "proposal": None,
            "diagnosis": None, "dry_run": None, "execution": None,
            "decision": {"status": "escalated", "proposal": None, "next_steps": [],
                         "reasons": ["model: OpenAIConnectionError"]}})

    page.route("**/api/cases/*", failed)
    sign_in(page, APPROVER)
    investigate(page, "Finding a customer's orders is slow")
    expect(page.get_by_role("heading", name="The AI model gave no usable answer")).to_be_visible()
    expect(page.get_by_text("Nothing was changed. Ask again in a few minutes.")).to_be_visible()
    expect(page.get_by_role("button", name="Approve and measure")).to_have_count(0)


def test_text_from_outside_is_never_html(page):
    sign_in(page, VIEWER)
    hostile = "slow <img src=x onerror=alert(1)> **orders** [link](https://example.com)"
    # A case as the API could send it, with hostile text wherever outside text can appear.
    page.route(re.compile(r"/api/cases/x$"), lambda route: route.fulfill(json={
        "case_id": "x", "status": "completed", "working": False, "database": "shopdb",
        "question": hostile, "execution": None, "proposal": None, "undo": "none",
        "decision": {"reasons": [hostile], "next_steps": [hostile]}, "follow_up": None,
        "diagnosis": {"diagnosis": "unknown", "answer": hostile, "evidence": [hostile],
                      "runbook_ids": ["RB-1"], "risk": "low", "trade_offs": []},
        "runbooks": [{"doc_id": "RB-1", "version": "1", "text": hostile}],
        "query_stats": [{"query": hostile}], "execution_ms": None}))
    page.goto(f"{URL}/#/case/x")
    press(page, "Show evidence plan, statistics, blockers, replication, runbooks")
    press(page, "RB-1, version 1")
    assert page.get_by_text("<img src=x").count() >= 6
    assert page.locator("main img, main a[href^=http], main strong").count() == 0


def test_a_lost_connection_is_shown_and_reading_goes_on(page):
    sign_in(page, VIEWER)
    expect(page.get_by_role("navigation")).to_be_visible()
    broken = re.compile(r"/api/cases/none$")
    page.route(broken, lambda route: route.fulfill(status=502, body="Bad gateway"))
    page.goto(f"{URL}/#/case/none")
    expect(page.get_by_text("The connection to the API is lost")).to_be_visible()
    page.unroute(broken)
    expect(page.get_by_text("Unknown case.")).to_be_visible()


# --- stop, delete, and open pages that stay the same ------------------------------------

LOOKING = {"status": "investigating", "working": True, "stopping": False, "source": "person",
           "proposal": None, "diagnosis": None, "decision": None, "execution": None, "trace": None}


def test_stop_asks_the_api_and_says_so(page):
    # The offline model is too fast to be stopped, so the page is told that it still works. One
    # route for the whole test: removing it while the page reads would answer a request twice.
    told = dict(LOOKING)
    page.route(re.compile(r"/api/cases/[0-9a-f-]{36}$"),
               lambda route: route.fulfill(json=route.fetch().json() | told))
    sign_in(page, VIEWER)
    investigate(page, "Finding a customer's orders is slow")
    expect(page.get_by_role("heading", name="Looking for the cause in shopdb")).to_be_visible()
    with page.expect_response("**/stop") as sent:
        press(page, "Stop")
    if sent.value.status == 200:  # the click was fast enough
        told.clear()
        expect(page.get_by_role("heading", name="This investigation was stopped")).to_be_visible()
        expect(page.get_by_text("A person pressed Stop")).to_be_visible()
    else:  # it had finished already, and the page passes that on
        assert sent.value.status == 409
        expect(page.get_by_role("alert")).to_be_visible()

    told |= LOOKING | {"stopping": True}
    page.goto(f"{URL}/#/case")
    page.go_back()  # a finished case is read again only when it is opened
    expect(page.get_by_text("Stopping...", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Stop", exact=True)).to_have_count(0)


def test_deleting_cases_asks_first_and_viewers_cannot(page):
    sign_in(page, VIEWER)
    investigate(page, "Customers cannot log in to the application")
    first = case_id(page)
    expect(in_list(page, first)).to_be_visible()
    for name in ("Select", "Delete this case"):
        expect(page.get_by_role("button", name=name)).to_have_count(0)
    press(page, "Sign out (viewer)")

    sign_in(page, APPROVER)
    investigate(page, "Customers cannot log in to the application")
    expect(page.get_by_role("button", name="Delete this case")).to_be_visible()
    second = case_id(page)
    assert second != first
    press(page, "Delete this case")
    press(page, "Cancel")
    expect(in_list(page, second)).to_be_visible()
    press(page, "Delete this case")
    press(page, "Delete")
    expect(page.get_by_role("heading", name="What is wrong with shopdb?")).to_be_visible()
    expect(in_list(page, second)).to_have_count(0)
    page.goto(f"{URL}/#/case/{second}")
    expect(page.get_by_text("This case was deleted")).to_be_visible()

    press(page, "Select")
    page.get_by_label(f"Select case {first[:8]}").check()
    press(page, "Delete selected (1)")
    page.keyboard.press("Escape")
    expect(in_list(page, first)).to_be_visible()
    press(page, "Delete selected (1)")
    press(page, "Delete")
    expect(page.get_by_text("1 case deleted.")).to_be_visible()
    expect(in_list(page, first)).to_have_count(0)

    open_page(page, "Audit")
    page.get_by_role("link", name="Activity").click()
    page.get_by_label("Case ID starts with").fill(first[:8])
    expect(page.get_by_text("deleted a case from the list")).to_have_count(1)
    expect(page.get_by_text(f"case {first[:8]}, deleted").first).to_be_visible()
    expect(page.get_by_role("link", name=f"case {first[:8]}")).to_have_count(0)


def test_two_windows_end_up_showing_the_same(page, browser):
    sign_in(page, APPROVER)
    reset(page)
    window = browser.new_context()
    other = window.new_page()
    other.goto(URL)
    sign_in(other, VIEWER)
    open_page(other, "Demo")
    expect(other.get_by_text("Nothing is locked")).to_be_visible()
    press(page, "Lock")
    expect(other.get_by_text(re.compile(r"Locked: session \d+ waits"))).to_be_visible(timeout=10_000)
    press(page, "Release")
    expect(other.get_by_text("Nothing is locked")).to_be_visible(timeout=10_000)

    open_page(other, "Case")
    investigate(page, "Finding a customer's orders is slow")
    case = case_id(page)
    expect(in_list(other, case)).to_contain_text("Waiting for approval", timeout=10_000)
    in_list(other, case).click()
    press(page, "Reject")
    expect(other.get_by_role("heading", name="This fix was rejected")).to_be_visible(timeout=10_000)
    press(page, "Delete this case")
    press(page, "Delete")
    expect(other.get_by_text("This case was deleted")).to_be_visible(timeout=10_000)
    expect(in_list(other, case)).to_have_count(0)
    window.close()


def test_a_page_says_when_the_api_is_away_and_recovers(page):
    sign_in(page, VIEWER)
    expect(page.get_by_text("Your questions")).to_have_count(0)
    page.route("**/api/changes", lambda route: route.fulfill(status=502, body="Bad gateway"))
    expect(page.get_by_role("alert")).to_contain_text("The API is not answering", timeout=10_000)
    page.unroute_all()
    expect(page.get_by_role("alert")).to_have_count(0, timeout=10_000)


def test_a_quiet_page_asks_only_for_changes(page):
    sign_in(page, VIEWER)
    page.wait_for_timeout(5000)  # the first reads
    asked = []
    page.on("request", lambda request: asked.append(request.url.rsplit("/api", 1)[-1]))
    page.wait_for_timeout(9000)
    assert 2 <= len(asked) <= 3 and set(asked) == {"/changes"}


def test_the_audit_page_reads_in_plain_words(page):
    sign_in(page, APPROVER)
    reset(page)
    investigate(page, "Finding a customer's orders is slow")
    case = case_id(page)
    press(page, "Reject")
    open_page(page, "Audit")
    expect(page.get_by_role("heading", name="Tool calls, time and errors")).to_be_visible()
    expect(page.get_by_text("Looked for the slowest queries")).to_be_visible()
    page.get_by_role("link", name="Activity").click()
    page.get_by_label("Case ID starts with").fill(case[:8])
    page.get_by_label("Type").select_option("Approvals and fixes")
    expect(page.get_by_text("Approver rejected a fix")).to_have_count(1)
    press(page, "Detail")
    expect(page.get_by_text("approval:rejected by approver")).to_be_visible()
    page.get_by_label("Search").fill("no such words")
    expect(page.get_by_text("No line matches.")).to_be_visible()
    press(page, "Clear the filters")
    page.get_by_role("link", name=f"case {case[:8]}").first.click()
    expect(page.get_by_role("heading", name="This fix was rejected")).to_be_visible()
    # The steps show the query itself, not its number inside PostgreSQL.
    expect(page.get_by_text(re.compile(r"^SELECT .* FROM orders WHERE customer_id = ")).first).to_be_visible()
    assert not re.search(r"\bs[0-9a-f]{14,16}\b", page.locator("main").inner_text())


def test_the_theme_is_remembered_and_nothing_else(page):
    page.emulate_media(color_scheme="light")
    sign_in(page, VIEWER)
    press(page, "Dark theme")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    assert page.evaluate("JSON.stringify(localStorage)") == '{"theme":"dark"}'


def test_no_movement_for_people_who_do_not_want_it(page):
    page.emulate_media(reduced_motion="reduce")
    sign_in(page, VIEWER)
    assert page.evaluate("getComputedStyle(document.querySelector('button')).transitionDuration") == "0s"


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_every_page_fits_a_phone(page, theme):
    page.emulate_media(color_scheme=theme)
    page.set_viewport_size({"width": 375, "height": 740})
    sign_in(page, APPROVER)
    expect(page.get_by_role("button", name="Menu")).to_be_visible()
    for name in PAGES:
        open_page(page, name)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        page.wait_for_load_state("load")
        page.wait_for_timeout(500)
        assert page.get_by_role("alert").count() == 0, name
        # One row, also with the long names of databases in the menu.
        expect(page.get_by_label("Database", exact=True).get_by_role("option")).to_have_count(3)
        assert page.locator("header").bounding_box()["height"] <= 64, name
        assert page.evaluate("document.documentElement.scrollWidth") <= 375, name
    open_page(page, "Case")
    press(page, "Earlier cases")
    expect(page.get_by_role("dialog", name="Earlier cases")).to_be_visible()
    press(page, "Close")
    expect(page.get_by_role("dialog")).to_have_count(0)


def test_a_pasted_slow_query_is_measured_and_fixed(page):
    sign_in(page, APPROVER)
    reset(page)
    open_page(page, "Case")
    page.get_by_label("What is wrong with shopdb?").fill("My report is slow")
    press(page, "Paste the slow query optional")
    pasted = page.get_by_label("One SELECT with its real values")
    pasted.fill("DROP TABLE orders")
    press(page, "Investigate")
    expect(page.get_by_role("alert")).to_contain_text("only SELECT queries are allowed")
    pasted.fill("SELECT id FROM orders WHERE total_amount = 123.45 ORDER BY id")
    press(page, "Investigate")
    expect(page.get_by_text("Proof afterwards")).to_be_visible()
    expect(page.get_by_text("This case's own test query, timed before and after")).to_be_visible()
    # The approver sees the query before deciding, without opening the evidence.
    expect(page.get_by_text("SELECT id FROM orders WHERE total_amount = ? ORDER BY id").first).to_be_visible()
    expect(page.get_by_role("heading", name="Is this the query you mean?")).to_be_visible()
    assert "123.45" not in page.inner_text("article")
    press(page, "Approve and measure")
    expect(page.get_by_role("heading", name=re.compile(r"Fixed: the query is [\d.]+% faster"))).to_be_visible()
    expect(page.get_by_text(re.compile(r"Middle value of \d+ runs before and \d+ after"))).to_be_visible()
    reset(page)


def test_only_the_approver_can_allow_test_queries(page):
    sign_in(page, VIEWER)
    open_page(page, "Databases")
    expect(page.get_by_text("off. A case can plan its own SELECT")).to_be_visible()
    expect(page.get_by_role("button", name="Allow test queries")).to_have_count(0)
    press(page, "Sign out (viewer)")
    sign_in(page, APPROVER)
    open_page(page, "Databases")
    press(page, "Allow test queries")
    press(page, "Switch off test queries")
    expect(page.get_by_role("button", name="Allow test queries")).to_be_visible()


def test_the_databases_page_shows_health_and_a_lock_while_it_lasts(page):
    sign_in(page, APPROVER)
    reset(page)
    open_page(page, "Databases")
    expect(page.get_by_text("Nobody is waiting for a lock")).to_be_visible()
    expect(page.get_by_text(re.compile(r"^Deadlocks: \d+"))).to_be_visible()
    health = page.get_by_role("region", name="Health of shopdb")
    expect(health.get_by_text(re.compile(r"^[\d.]+%, \d+ in use, \d+ allowed$"))).to_be_visible()
    expect(health.get_by_text(re.compile(r"^[\d.]+%, [\d,.]+ GB free$|^[\d.]+% free"))).to_be_visible()
    expect(health.get_by_text("Docker's disk")).to_be_visible()
    # There is no standby here: a reason, and never a zero.
    lag = health.get_by_role("listitem").filter(has_text="Standby lag")
    expect(lag).to_contain_text("Unavailable")
    open_page(page, "Demo")
    press(page, "Lock")
    open_page(page, "Databases")
    expect(page.get_by_text("1 session waiting for a lock")).to_be_visible()
    expect(page.get_by_text(re.compile(r"has waited \d+ s for session \d+"))).to_be_visible()
    reset(page)


def test_a_finished_case_names_its_kind_of_problem(page):
    sign_in(page, APPROVER)
    reset(page)
    investigate(page, "Finding a customer's orders is slow")
    expect(page.get_by_text("Kind of problem: Slow query")).to_be_visible()


@pytest.mark.parametrize("width", [768, 1024, 1280])
def test_the_menu_stays_on_one_row(page, width):
    page.set_viewport_size({"width": width, "height": 800})
    sign_in(page, APPROVER)
    expect(page.get_by_label("Database", exact=True).get_by_role("option")).to_have_count(3)
    for name in PAGES:
        open_page(page, name)
        page.wait_for_timeout(300)
        assert page.locator("header").bounding_box()["height"] <= 64, name
        assert page.evaluate("document.documentElement.scrollWidth") <= width, name

"""The approved test queries of the lab, for the demo buttons and the automated tests.

An index is offered for approval only when one of these, or the case's own test query
(app/testquery.py), can measure its effect.
"""

from pydantic import BaseModel

OWN = "own"  # the handle of a case's own test query (app/testquery.py)


class Query(BaseModel, frozen=True):  # frozen: cannot be changed while running
    id: str
    title: str
    table: str
    sql: str
    # An index we expect to help, for the offline fake model and the allow-list check.
    # The real model never sees it. Empty: no index is expected to help.
    known_index: tuple[str, ...] = ()


QUERIES = {
    "Q1": Query(
        id="Q1", title="one customer's recent orders", table="orders",
        sql="SELECT id, customer_id, status, total_amount, created_at FROM orders "
            "WHERE customer_id = 4242 ORDER BY created_at DESC, id DESC LIMIT 20",
        known_index=("customer_id", "created_at DESC", "id DESC")),
    "Q2": Query(
        id="Q2", title="the totals of one day's orders", table="orders",
        sql="SELECT count(*), sum(total_amount) FROM orders "
            "WHERE created_at >= '2026-06-01' AND created_at < '2026-06-02'",
        known_index=("created_at",)),
    "Q3": Query(
        id="Q3", title="looking up a customer by name", table="customers",
        sql="SELECT id, name, city FROM customers WHERE name = 'Customer 4242' ORDER BY id",
        known_index=("name",)),
    # A third of the table matches, so an index is unlikely to be the answer.
    "Q4": Query(
        id="Q4", title="the totals of all new orders", table="orders",
        sql="SELECT count(*), sum(total_amount) FROM orders WHERE status = 'new'"),
}

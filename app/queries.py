"""The allow-list. The model only picks an ID from here; it never writes SQL that runs."""

from pydantic import BaseModel


class Query(BaseModel, frozen=True):  # frozen: cannot be changed while running
    id: str
    sql: str
    change_id: str  # the one change that can speed this query up


class Change(BaseModel, frozen=True):
    id: str
    target: str  # the table that is changed
    index_name: str
    sql: str


QUERIES = {
    # Q1: the recent orders of customer 4242.
    "Q1": Query(
        id="Q1",
        sql="SELECT id, customer_id, status, total_amount, created_at FROM orders "
            "WHERE customer_id = 4242 ORDER BY created_at DESC, id DESC LIMIT 20",
        change_id="CHG1",
    ),
}

CHANGES = {
    "CHG1": Change(
        id="CHG1",
        target="orders",
        index_name="idx_orders_customer_created",
        sql="CREATE INDEX idx_orders_customer_created ON orders "
            "(customer_id, created_at DESC, id DESC)",
    ),
}

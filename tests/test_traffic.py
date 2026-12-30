"""The made-up warehouse application puts back everything it takes."""

from contextlib import nullcontext

from app import traffic


def test_a_sale_never_changes_the_stock_and_locks_in_one_order():
    class Connection:
        def __init__(self):
            self.changes = []

        def transaction(self):
            return nullcontext()

        def execute(self, sql, values):
            self.changes.append(values)

    conn = Connection()
    traffic.sell_and_restock(conn, [9, 2, 5])
    assert conn.changes == [(-1, 2), (-1, 5), (-1, 9), (1, 2), (1, 5), (1, 9)]

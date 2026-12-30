"""A made-up warehouse application at work on the warehouse database. Not part of the agent.

Several workers sell and restock products in normal transactions. Every few minutes one keeps
its transaction open for 40 to 60 seconds, like a program that waits for a person, so others
really have to wait. Every transaction puts back what it took, so the stock never drifts,
also when this program is stopped halfway.

docker compose --profile traffic up -d --build
"""

import logging
import os
import random
import threading
import time

import psycopg

from app.config import RDS_CERTIFICATES

WORKERS = 4
POPULAR = 12                    # they all sell the same few products, so they meet
PAUSE_SECONDS = (1.0, 4.0)      # between two sales
HOLD_SECONDS = (40, 60)         # how long the slow transaction stays open
BETWEEN_HOLDS = (240, 420)      # from the end of one to the start of the next
FIRST_HOLD = 20


def connect() -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ["TRAFFIC_HOST"], dbname="warehouse", user="warehouse_app",
        sslmode="verify-full", sslrootcert=RDS_CERTIFICATES,
        password=os.environ["TRAFFIC_PASSWORD"], connect_timeout=5,
        application_name="warehouse")


def sell_and_restock(conn: psycopg.Connection, products: list[int], hold: float = 0) -> None:
    """One transaction. The products are locked in a fixed order, so there is no deadlock."""
    products = sorted(products)
    with conn.transaction():
        for change in (-1, 1):
            for product in products:
                conn.execute("UPDATE products SET stock = stock + %s WHERE id = %s",
                             (change, product))
            if change == -1:
                time.sleep(hold)


def _repeat(work) -> None:
    """Keep working. After a lost connection, connect again."""
    while True:
        try:
            with connect() as conn:
                while True:
                    work(conn)
        except psycopg.Error as error:
            logging.warning("warehouse: %s, trying again", type(error).__name__)
            time.sleep(5)


def worker(conn: psycopg.Connection) -> None:
    sell_and_restock(conn, random.sample(range(1, POPULAR + 1), 2))
    time.sleep(random.uniform(*PAUSE_SECONDS))


def slow_worker(conn: psycopg.Connection) -> None:
    seconds = random.uniform(*HOLD_SECONDS)
    logging.info("warehouse: one transaction now stays open for %.0f seconds", seconds)
    sell_and_restock(conn, [1, 2, 3], hold=seconds)
    time.sleep(random.uniform(*BETWEEN_HOLDS))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    for _ in range(WORKERS):
        threading.Thread(target=_repeat, args=(worker,), daemon=True).start()
    time.sleep(FIRST_HOLD)
    _repeat(slow_worker)


if __name__ == "__main__":
    main()

"""Disk numbers of an Amazon RDS server, which PostgreSQL itself cannot see.

Optional: it needs an access key in .env that may only call cloudwatch:GetMetricData.
"""

import re
import threading
import time
from datetime import datetime, timedelta, timezone

from app.config import get_settings

KEEP_SECONDS = 60       # Amazon counts requests, and new values come once a minute at most
LOOK_BACK_MINUTES = 15  # the newest value in this time is used
# https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/rds-metrics.html
METRICS = ("FreeStorageSpace", "ReadLatency", "WriteLatency", "ReplicaLag")
# name.abc123.ap-northeast-1.rds.amazonaws.com. A cluster or proxy has "cluster-..." or
# "proxy-..." in the second place: that address is not one server, so it has no numbers.
INSTANCE = re.compile(r"([a-z][a-z0-9-]*)\.[a-z0-9]+\.([a-z0-9-]+)\.rds\.amazonaws\.com")

_lock = threading.Lock()
_kept: dict[str, tuple[float, dict | str]] = {}


def instance_of(host: str) -> tuple[str, str] | None:
    """The name and region of one RDS server, or None for any other address."""
    found = INSTANCE.fullmatch(host.lower())
    return (found[1], found[2]) if found else None


def _client(region: str):
    # Loaded only when it is used. The key is always given, so no other key is searched for.
    import botocore.session
    from botocore.config import Config

    settings = get_settings()
    return botocore.session.Session().create_client(
        "cloudwatch", region_name=region,
        aws_access_key_id=settings.cloudwatch_access_key.get_secret_value(),
        aws_secret_access_key=settings.cloudwatch_secret_key.get_secret_value(),
        config=Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2}))


def _ask(server: str, region: str) -> dict[str, tuple[float, datetime]]:
    """The newest value of each metric and its time. A metric without values is left out."""
    now = datetime.now(timezone.utc)
    queries = [{"Id": name.lower(), "MetricStat": {
        "Metric": {"Namespace": "AWS/RDS", "MetricName": name,
                   "Dimensions": [{"Name": "DBInstanceIdentifier", "Value": server}]},
        "Period": 60, "Stat": "Average"}} for name in METRICS]
    reply = _client(region).get_metric_data(
        MetricDataQueries=queries, StartTime=now - timedelta(minutes=LOOK_BACK_MINUTES),
        EndTime=now, ScanBy="TimestampDescending")
    ids = {name.lower(): name for name in METRICS}
    return {ids[row["Id"]]: (row["Values"][0], row["Timestamps"][0])
            for row in reply["MetricDataResults"] if row["Values"]}


def read(host: str) -> dict[str, tuple[float, datetime]] | str:
    """The metrics of this RDS server, or a text that says why there are none."""
    found = instance_of(host)
    if not found:
        return "this address is not one RDS server, so CloudWatch has no numbers for it"
    settings = get_settings()
    if not (settings.cloudwatch_access_key.get_secret_value()
            and settings.cloudwatch_secret_key.get_secret_value()):
        return "CLOUDWATCH_ACCESS_KEY and CLOUDWATCH_SECRET_KEY are not set in .env"
    with _lock:  # one question at a time, so two readers never ask the same
        kept_at, kept = _kept.get(host, (0.0, None))
        if kept is not None and time.monotonic() - kept_at < KEEP_SECONDS:
            return kept
        try:
            answer = _ask(*found)
        except Exception as error:  # refused, unreachable, wrong key
            # Only the kind: the message names the account.
            code = getattr(error, "response", {}).get("Error", {}).get("Code")
            answer = f"CloudWatch gave no answer ({code or type(error).__name__})"
        _kept[host] = (time.monotonic(), answer)
        return answer

"""A remote database: short settings in .env, Amazon's certificates and CloudWatch numbers."""

from datetime import datetime, timezone

import pytest

from app import cloudwatch, health
from app.config import CERTIFICATES, RDS_CERTIFICATES, get_other_databases
from app.db import NotConfigured, _other_login, using
from app.policy import judged

RDS = "shop.abc123xyz.ap-northeast-1.rds.amazonaws.com"
AT = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def crm(monkeypatch):
    monkeypatch.setenv("OTHER_DATABASES", "crm")
    for name, value in [("HOST", RDS), ("DATABASE", "shop"), ("PASSWORD", "m")]:
        monkeypatch.setenv(f"DB_CRM_{name}", value)
    cloudwatch._kept.clear()
    return monkeypatch


# --- settings ------------------------------------------------------------------------------

def test_host_database_and_password_are_enough(crm):
    found = get_other_databases()["crm"]
    assert (found.user, found.sslmode, found.port) == ("querymind_monitor", "verify-full", 5432)
    assert found.reader_user == found.change_user == ""
    assert _other_login("crm", "monitor")["sslrootcert"] == RDS_CERTIFICATES
    for role in ("reader", "change"):
        with pytest.raises(NotConfigured):
            _other_login("crm", role)
        crm.setenv(f"DB_CRM_{role.upper()}_PASSWORD", "p")
        assert _other_login("crm", role)["user"] == f"querymind_{role}"


def test_old_settings_keep_working(crm):
    for name, value in [("HOST", "db.example.com"), ("USER", "watcher"), ("READER_USER", "clerk"),
                        ("READER_PASSWORD", "r"), ("CHANGE_USER", "fixer"),
                        ("CHANGE_PASSWORD", "c")]:
        crm.setenv(f"DB_CRM_{name}", value)
    logins = {role: _other_login("crm", role) for role in ("monitor", "reader", "change")}
    assert [login["user"] for login in logins.values()] == ["watcher", "clerk", "fixer"]
    assert logins["monitor"]["sslrootcert"] == CERTIFICATES
    crm.setenv("DB_CRM_HOST", RDS)
    crm.setenv("DB_CRM_SSLROOTCERT", "/app/certs/mine.pem")  # a chosen file always wins
    assert _other_login("crm", "monitor")["sslrootcert"] == "/app/certs/mine.pem"


def test_a_missing_password_is_named(crm):
    crm.delenv("DB_CRM_PASSWORD")
    assert "DB_CRM_PASSWORD" in get_other_databases()["crm"]


def test_amazons_certificates_can_be_read_by_the_app():
    with open(RDS_CERTIFICATES, encoding="utf-8") as file:
        assert "BEGIN CERTIFICATE" in file.read()


# --- CloudWatch ------------------------------------------------------------------------------

class FakeAmazon:
    def __init__(self, values: dict, error: Exception | None = None):
        self.values, self.error, self.calls = values, error, []

    def get_metric_data(self, **question):
        self.calls.append(question)
        if self.error:
            raise self.error
        return {"MetricDataResults": [
            {"Id": name.lower(), "Values": values, "Timestamps": [AT] * len(values)}
            for name, values in self.values.items()]}


def numbers(monkeypatch, amazon: FakeAmazon) -> dict[str, dict]:
    monkeypatch.setenv("CLOUDWATCH_ACCESS_KEY", "id")
    monkeypatch.setenv("CLOUDWATCH_SECRET_KEY", "secret")
    monkeypatch.setattr(cloudwatch, "_client", lambda region: amazon)
    with using("crm"):
        return {row["name"]: row for row in judged(health.storage())}


def test_seconds_become_milliseconds_and_the_answer_is_kept_for_a_minute(crm):
    amazon = FakeAmazon({"FreeStorageSpace": [1.5 * 1024**3, 9e12], "ReadLatency": [0.025],
                         "WriteLatency": [0.0004], "ReplicaLag": []})
    found = numbers(crm, amazon)
    assert found["storage_free"]["value"] == 1.5 * 1024**3 and found["storage_free"]["high"]
    assert found["disk_read_latency"]["value"] == 25 and found["disk_read_latency"]["high"]
    assert found["disk_write_latency"]["value"] == 0.4 and not found["disk_write_latency"]["high"]
    assert found["cloudwatch_lag"]["value"] is None
    assert "only a read replica" in found["cloudwatch_lag"]["reason"]
    assert found["storage_free"]["measured_at"].startswith("2026-01-01T12:00")
    numbers(crm, amazon)
    assert len(amazon.calls) == 1
    metric = amazon.calls[0]["MetricDataQueries"][0]["MetricStat"]["Metric"]
    assert metric["Namespace"] == "AWS/RDS"
    assert metric["Dimensions"] == [{"Name": "DBInstanceIdentifier", "Value": "shop"}]


def test_without_a_key_nothing_is_asked_and_nothing_is_guessed(crm):
    crm.setattr(cloudwatch, "_client", lambda region: pytest.fail("asked without a key"))
    crm.delenv("CLOUDWATCH_ACCESS_KEY", raising=False)
    with using("crm"):
        found = health.storage()
    assert {row.status for row in found} == {"unavailable"}
    assert "CLOUDWATCH_ACCESS_KEY" in found[0].reason


def test_a_refusal_shows_its_kind_and_not_the_account(crm):
    class Refused(Exception):
        response = {"Error": {"Code": "AccessDenied", "Message": "user arn:aws:iam::123456789012"}}

    found = numbers(crm, FakeAmazon({}, Refused("arn:aws:iam::123456789012")))
    assert {row["status"] for row in found.values()} == {"unavailable"}
    assert "AccessDenied" in found["storage_free"]["reason"] and "123456" not in str(found)


def test_only_the_address_of_one_server_has_numbers():
    assert cloudwatch.instance_of(RDS) == ("shop", "ap-northeast-1")
    for host in ["shop.cluster-abc.ap-northeast-1.rds.amazonaws.com", "db.example.com",
                 "shop.proxy-abc.ap-northeast-1.rds.amazonaws.com", RDS + ".evil.com"]:
        assert cloudwatch.instance_of(host) is None


def test_the_real_library_accepts_our_question(monkeypatch):
    """Everything up to the network: the client, our parameters and the signing."""
    monkeypatch.setenv("CLOUDWATCH_ACCESS_KEY", "id")
    monkeypatch.setenv("CLOUDWATCH_SECRET_KEY", "secret")
    client = cloudwatch._client("ap-northeast-1")
    sent = []

    def stop(request, **_):
        sent.append(request)
        raise ConnectionError("not sent")

    client.meta.events.register("before-send.cloudwatch.GetMetricData", stop)
    monkeypatch.setattr(cloudwatch, "_client", lambda region: client)
    with pytest.raises(Exception):
        cloudwatch._ask("shop", "ap-northeast-1")
    assert sent and "ap-northeast-1" in sent[0].url and b"AWS4-HMAC-SHA256" in (
        sent[0].headers["Authorization"].encode() if isinstance(
            sent[0].headers["Authorization"], str) else sent[0].headers["Authorization"])

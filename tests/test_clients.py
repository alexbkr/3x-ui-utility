"""Тесты clients_info (query_clients, extract_last_ip)."""
import re
import sqlite3

import pytest

import clients_info as ci


SCHEMA = """
CREATE TABLE clients (
    id INTEGER PRIMARY KEY,
    email TEXT,
    sub_id TEXT
);
CREATE TABLE client_traffics (
    email TEXT,
    last_online INTEGER
);
CREATE TABLE client_hwids (
    sub_id TEXT,
    hwid_hash TEXT,
    first_seen INTEGER,
    last_seen INTEGER,
    user_agent TEXT,
    device_os TEXT,
    os_version TEXT,
    device_model TEXT
);
CREATE TABLE inbound_client_ips (
    client_email TEXT,
    ips TEXT
);
"""


@pytest.fixture
def client_db_path(tmp_path):
    path = str(tmp_path / "clients.db")
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.executemany(
        "INSERT INTO clients (id, email, sub_id) VALUES (?,?,?)",
        [(12, "alice", "sub-a"), (15, "bob", "sub-b")],
    )
    conn.executemany(
        "INSERT INTO client_traffics (email, last_online) VALUES (?,?)",
        [("alice", 1000), ("bob", 2000)],
    )
    conn.executemany(
        "INSERT INTO client_hwids "
        "(sub_id, hwid_hash, first_seen, last_seen, user_agent, device_os, os_version, device_model) "
        "VALUES (?,?,?,?,?,?,?,?)",
        [
            ("sub-b", "hw1", 111, 222, "ua1", "macOS", "15.6", "MacBook Air"),
            ("sub-b", "hw2", 333, 444, "ua2", "Windows", "10", "Katana"),
            ("sub-orphan", "hw3", 555, 666, "ua3", "Android", "13", "OrphanPhone"),
        ],
    )
    conn.execute(
        "INSERT INTO inbound_client_ips (client_email, ips) VALUES (?,?)",
        ("alice", '[{"ip":"[2001:db8::1234]","timestamp":123}]'),
    )
    conn.commit()
    conn.close()
    return path


# ---------------------------------------------------------------------------
# extract_last_ip
# ---------------------------------------------------------------------------
def test_extract_last_ip_bracketed_v6():
    ips = '[{"ip":"[2001:db8::1234]","timestamp":123}]'
    assert ci.extract_last_ip(ips) == "2001:db8::1234"


def test_extract_last_ip_plain_v4():
    ips = '[{"ip":"203.0.113.10","timestamp":123}]'
    assert ci.extract_last_ip(ips) == "203.0.113.10"


def test_extract_last_ip_picks_max_timestamp():
    ips = '[{"ip":"[1111::1]","timestamp":10},{"ip":"[2222::2]","timestamp":20}]'
    assert ci.extract_last_ip(ips) == "2222::2"


def test_extract_last_ip_empty_and_garbage():
    assert ci.extract_last_ip(None) is None
    assert ci.extract_last_ip("") is None
    assert ci.extract_last_ip("not json") is None
    assert ci.extract_last_ip("[]") is None


# ---------------------------------------------------------------------------
# query_clients
# ---------------------------------------------------------------------------
def test_query_clients_structure(client_db_path):
    conn = sqlite3.connect(client_db_path)
    try:
        clients = ci.query_clients(conn)
    finally:
        conn.close()

    assert [c["email"] for c in clients] == ["alice", "bob"]

    alice = clients[0]
    assert alice["id"] == 12
    assert alice["last_online"] == 1000
    assert alice["last_ip"] == "2001:db8::1234"
    assert alice["devices"] == []

    bob = clients[1]
    assert bob["last_ip"] is None
    assert len(bob["devices"]) == 2
    assert [d["device_model"] for d in bob["devices"]] == ["Katana", "MacBook Air"]
    assert bob["devices"][0]["device_os"] == "Windows"


def test_query_clients_excludes_orphan_devices(client_db_path):
    conn = sqlite3.connect(client_db_path)
    try:
        clients = ci.query_clients(conn)
    finally:
        conn.close()
    all_models = [d["device_model"] for c in clients for d in c["devices"]]
    assert "OrphanPhone" not in all_models


def test_fmt_ts():
    assert ci._fmt_ts(None) == "—"
    assert ci._fmt_ts(0) == "—"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", ci._fmt_ts(1700000000000))

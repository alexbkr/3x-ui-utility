import sqlite3

import pytest

import audit


SCHEMA = """
CREATE TABLE clients (
    id INTEGER PRIMARY KEY,
    email TEXT,
    sub_id TEXT,
    enable INTEGER,
    expiry_time INTEGER
);
CREATE TABLE client_hwids (sub_id TEXT, hwid_hash TEXT);
CREATE TABLE client_traffics (email TEXT, up INTEGER, down INTEGER);
CREATE TABLE client_inbounds (client_id INTEGER, inbound_id INTEGER);
CREATE TABLE inbounds (
    id INTEGER PRIMARY KEY,
    port INTEGER,
    protocol TEXT,
    enable INTEGER,
    settings TEXT,
    stream_settings TEXT
);
CREATE TABLE settings (id INTEGER PRIMARY KEY, key TEXT, value TEXT);
"""


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA)
    c.executemany(
        "INSERT INTO clients (id, email, sub_id, enable, expiry_time) VALUES (?,?,?,?,?)",
        [
            (1, "alice", "sub-a", 1, 0),
            (2, "bob", "sub-b", 1, 0),
            (3, "carol", "sub-c", 1, 1000),
            (4, "dave", "sub-d", 1, 0),
        ],
    )
    c.executemany(
        "INSERT INTO client_hwids (sub_id, hwid_hash) VALUES (?,?)",
        [("sub-a", "hw1"), ("sub-orphan", "hw9")],
    )
    c.executemany(
        "INSERT INTO client_traffics (email, up, down) VALUES (?,?,?)",
        [("alice", 100, 200), ("carol", -5, 0), ("ghost", 1, 1)],
    )
    c.executemany(
        "INSERT INTO client_inbounds (client_id, inbound_id) VALUES (?,?)",
        [(1, 10), (2, 11), (3, 10), (4, 10), (99, 10)],
    )
    c.executemany(
        "INSERT INTO inbounds (id, port, protocol, enable, settings, stream_settings) "
        "VALUES (?,?,?,?,?,?)",
        [
            (10, 443, "vless", 1,
             '{"clients":[{"email":"alice","enable":true},'
             '{"email":"carol","enable":false},{"email":"eve","enable":true}]}', "{}"),
            (11, 1488, "vless", 0, '{"clients":[{"email":"bob","enable":true}]}', "{}"),
            (12, 443, "vless", 0, '{"clients":[]}', "{}"),
            (13, 100, "vmess", 1, "not json", "{}"),
        ],
    )
    c.executemany(
        "INSERT INTO settings (key, value) VALUES (?,?)",
        [("webPort", "2053"), ("xrayTemplateConfig", '{"a":1}')],
    )
    c.commit()
    yield c
    c.close()


def test_orphan_hwids(conn):
    assert audit.orphan_hwids(conn) == [{"sub_id": "sub-orphan", "devices": 1}]


def test_dead_clients(conn):
    assert audit.dead_clients(conn) == [
        {"email": "bob", "ports": "1488", "inbound_enable": "0"}
    ]


def test_clients_json_sync(conn):
    assert audit.clients_json_sync(conn) == [
        {"kind": "no_inbound", "email": "dave"},
        {"kind": "not_in_table", "email": "eve"},
        {"kind": "enable_mismatch", "email": "carol", "table": 1, "json": 0},
    ]


def test_duplicate_ports(conn):
    assert audit.duplicate_ports(conn) == [{"port": 443, "protocol": "vless", "count": 2}]


def test_invalid_json(conn):
    assert audit.invalid_json(conn) == [{"id": 13, "field": "settings"}]


def test_expired_enabled(conn):
    assert audit.expired_enabled(conn) == [{"email": "carol", "expiry": 1000}]


def test_negative_counters(conn):
    assert audit.negative_counters(conn) == [{"email": "carol", "up": -5, "down": 0}]


def test_fk_orphans(conn):
    assert audit.fk_orphans(conn) == [
        {"kind": "client_traffics", "email": "ghost"},
        {"kind": "client_inbounds", "client_id": 99, "inbound_id": 10},
    ]


def test_empty_inbounds(conn):
    assert audit.empty_inbounds(conn) == [
        {"kind": "no_clients", "id": 12, "port": 443, "protocol": "vless", "enable": 0},
        {"kind": "no_clients", "id": 13, "port": 100, "protocol": "vmess", "enable": 1},
        {"kind": "no_enabled_clients", "id": 13, "port": 100},
    ]


def test_print_report_smoke(conn, capsys):
    audit.print_report(conn)
    out = capsys.readouterr().out
    assert "АУДИТ ЦЕЛОСТНОСТИ" in out
    assert "Итог:" in out

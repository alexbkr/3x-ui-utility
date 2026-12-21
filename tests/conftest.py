import json
import sqlite3

import pytest


SCHEMA = """
CREATE TABLE IF NOT EXISTS inbounds (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          INTEGER DEFAULT 0,
    up               INTEGER DEFAULT 0,
    down             INTEGER DEFAULT 0,
    total            INTEGER DEFAULT 0,
    remark           TEXT,
    enable           INTEGER DEFAULT 1,
    expiry_time      INTEGER DEFAULT 0,
    listen           TEXT,
    port             INTEGER,
    protocol         TEXT,
    settings         TEXT,
    stream_settings  TEXT,
    share_addr       TEXT,
    tag              TEXT,
    sniffing         TEXT,
    allocate         TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    key   TEXT,
    value TEXT
);
"""


def _inbounds():
    return [
        (
            1,
            "Основной VLESS Reality",
            443,
            "203.0.113.10",
            "vless",
            json.dumps({
                "clients": [{"id": "11111111-1111-1111-1111-111111111111",
                             "email": "alice", "flow": "xtls-rprx-vision"}],
                "decryption": "none",
                "fallbacks": [],
            }),
            json.dumps({
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "show": False,
                    "dest": "example.com:443",
                    "xver": 0,
                    "serverNames": ["example.com"],
                    "privateKey": "x",
                    "shortIds": [""],
                    "settings": {"clients": []},
                },
                "externalProxy": [
                    {"dest": "198.51.100.7", "port": 443},
                    {"dest": "2001:db8::5", "port": 443},
                ],
                "tcpSettings": {"acceptProxyProtocol": False, "header": {"type": "none"}},
            }),
            '["198.51.100.30"]',
        ),
        (
            2,
            "Каскад IPv6",
            10086,
            "2001:db8::1",
            "dokodemo-door",
            json.dumps({"address": "2001:db8::99", "port": 10086, "network": "tcp"}),
            json.dumps({"network": "tcp", "security": "none",
                        "tcpSettings": {"header": {"type": "none"}}}),
            "2001:db8::66",
        ),
        (
            3,
            "VMess WS",
            8080,
            "",
            "vmess",
            json.dumps({"clients": [{"id": "33333333-3333-3333-3333-333333333333",
                                     "email": "bob"}]}),
            json.dumps({"network": "ws", "security": "none",
                        "wsSettings": {"path": "/ws", "headers": {}}}),
            None,
        ),
    ]


def _settings():
    return [
        ("webPort", "2053"),
        ("subPort", "2096"),
        ("xrayTemplateConfig", json.dumps({
            "routing": {"rules": [{"type": "field", "outboundTag": "blocked",
                                   "ip": ["203.0.113.99"]}]},
        })),
    ]


def build_db(path):
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.executemany(
        "INSERT INTO inbounds (id, remark, port, listen, protocol, settings, stream_settings, share_addr) "
        "VALUES (?,?,?,?,?,?,?,?)",
        _inbounds(),
    )
    conn.executemany("INSERT INTO settings (key, value) VALUES (?,?)", _settings())
    conn.commit()
    return conn


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "x-ui.db")
    conn = build_db(path)
    conn.close()
    return path

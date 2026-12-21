import json
import sqlite3

import pytest

import db_processor as dbp


@pytest.mark.parametrize("ip,expected", [
    ("203.0.113.10", 4),
    ("2001:db8::1", 6),
    ("127.0.0.1", None),
    ("0.0.0.0", None),
    ("::1", None),
    ("not-an-ip", None),
    ("999.999.999.999", None),
])
def test_get_ip_version(ip, expected):
    assert dbp.get_ip_version(ip) == expected


def test_find_ips_v4_and_v6():
    text = "listen 203.0.113.10, extra 198.51.100.7 and 2001:db8::1"
    assert dbp.find_ips_in_text(text) == {"203.0.113.10", "198.51.100.7", "2001:db8::1"}


def test_find_ips_compressed_ipv6():
    assert dbp.find_ips_in_text("2606:4700:4700::1111") == {"2606:4700:4700::1111"}


def test_discover_finds_all_locations(db_path):
    conn = sqlite3.connect(db_path)
    try:
        found = dbp.discover_ips(conn)
    finally:
        conn.close()
    assert set(found.keys()) == {
        "203.0.113.10", "198.51.100.7", "2001:db8::5", "198.51.100.30",
        "2001:db8::1", "2001:db8::66", "2001:db8::99", "203.0.113.99",
    }


def test_search_for_ips_returns_only_specified(db_path):
    conn = sqlite3.connect(db_path)
    try:
        found = dbp.search_for_ips(conn, ["203.0.113.10", "2001:db8::1"])
    finally:
        conn.close()
    assert set(found.keys()) == {"203.0.113.10", "2001:db8::1"}


def test_build_map_more_old_than_new():
    found = {"1.1.1.1": ["a"], "2.2.2.2": ["b"], "3.3.3.3": ["c"]}
    m, unmatched = dbp.build_replacement_map(found, ["11.11.11.11", "22.22.22.22"], [])
    assert m == {
        "1.1.1.1": "11.11.11.11",
        "2.2.2.2": "22.22.22.22",
        "3.3.3.3": "22.22.22.22",
    }
    assert unmatched == []


def test_build_map_v4_v6_independent():
    found = {
        "1.1.1.1": ["a"], "2.2.2.2": ["b"], "3.3.3.3": ["c"],
        "2001:db8::1": ["d"],
    }
    m, unmatched = dbp.build_replacement_map(
        found,
        ["11.11.11.11", "22.22.22.22"],
        ["2001:db8::100", "2001:db8::200"],
    )
    assert m == {
        "1.1.1.1": "11.11.11.11",
        "2.2.2.2": "22.22.22.22",
        "3.3.3.3": "22.22.22.22",
        "2001:db8::1": "2001:db8::100",
    }
    assert unmatched == []


def test_replace_ips_in_str_word_boundary_v4():
    m = {"203.0.113.10": "192.0.2.1"}
    assert dbp.replace_ips_in_str("203.0.113.10 203.0.113.100", m) == "192.0.2.1 203.0.113.100"


REPLACEMENT = {
    "203.0.113.10": "192.0.2.10",
    "198.51.100.7": "192.0.2.11",
    "2001:db8::5": "2001:db8::aaaa",
    "198.51.100.30": "192.0.2.30",
    "2001:db8::1": "2001:db8::bbbb",
    "2001:db8::66": "2001:db8::6666",
    "2001:db8::99": "2001:db8::cccc",
    "203.0.113.99": "192.0.2.12",
}


def _fetch(conn):
    c = conn.cursor()
    c.execute("SELECT id, listen, share_addr, settings, stream_settings FROM inbounds ORDER BY id")
    inbounds = c.fetchall()
    c.execute("SELECT key, value FROM settings ORDER BY key")
    settings = c.fetchall()
    return inbounds, settings


def test_apply_replacements_updates_all_fields(db_path):
    conn = sqlite3.connect(db_path)
    try:
        applied = dbp.apply_replacements(conn, REPLACEMENT)
        inbounds, settings = _fetch(conn)
    finally:
        conn.close()

    assert set(applied) == set(REPLACEMENT.items())

    by_id = {r[0]: r for r in inbounds}
    _, listen1, share1, settings1, stream1 = by_id[1]
    assert listen1 == "192.0.2.10"
    assert json.loads(share1) == ["192.0.2.30"]
    stream1 = json.loads(stream1)
    assert stream1["externalProxy"][0]["dest"] == "192.0.2.11"
    assert stream1["externalProxy"][1]["dest"] == "2001:db8::aaaa"
    assert stream1["realitySettings"]["dest"] == "example.com:443"

    _, listen2, share2, settings2, _ = by_id[2]
    assert listen2 == "2001:db8::bbbb"
    assert share2 == "2001:db8::6666"
    assert json.loads(settings2)["address"] == "2001:db8::cccc"

    settings_dict = dict(settings)
    assert "192.0.2.12" in settings_dict["xrayTemplateConfig"]
    assert "203.0.113.99" not in settings_dict["xrayTemplateConfig"]


def test_apply_replacements_idempotent(db_path):
    conn = sqlite3.connect(db_path)
    try:
        dbp.apply_replacements(conn, REPLACEMENT)
        after_first = _fetch(conn)
        dbp.apply_replacements(conn, REPLACEMENT)
        after_second = _fetch(conn)
    finally:
        conn.close()
    assert after_first == after_second


@pytest.mark.parametrize("host,expected", [
    ("203.0.113.10", True),
    ("2001:db8::1", True),
    ("server.example.com", True),
    ("", False),
    ("not a host", False),
    ("bad_host!", False),
])
def test_validate_host(host, expected):
    assert dbp.validate_host(host) is expected


@pytest.mark.parametrize("port,expected", [
    ("22", True),
    (22, True),
    ("65535", True),
    ("0", False),
    ("65536", False),
    ("abc", False),
    ("", False),
    (None, False),
])
def test_validate_port(port, expected):
    assert dbp.validate_port(port) is expected


@pytest.mark.parametrize("stderr,expected", [
    ("Permission denied, please try again.", "Неверное имя пользователя или ключ."),
    ("ssh: connect to host 1.2.3.4 port 22: Connection refused", "SSH-порт закрыт или sshd не запущен."),
    ("ssh: connect to host x port 22: Connection timed out", "Таймаут подключения."),
    ("ssh: connect to host 1.2.3.4 port 22: No route to host", "Хост недоступен."),
    ("ssh: Could not resolve hostname foo: Name or service not known", "Не удалось разрешить хост."),
    ("some other error", "Не удалось подключиться по SSH."),
])
def test_classify_ssh_error(stderr, expected):
    assert dbp.classify_ssh_error(stderr) == expected

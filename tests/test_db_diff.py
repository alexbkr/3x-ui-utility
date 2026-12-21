import shutil
import sqlite3

import pytest

import db_diff


def _base_db(tmp_path):
    path = str(tmp_path / "base.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE clients (id INTEGER PRIMARY KEY, email TEXT, sub_id TEXT);
        CREATE TABLE inbounds (id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT);
        CREATE TABLE settings (id INTEGER PRIMARY KEY, key TEXT, value TEXT);
        CREATE TABLE client_traffics (email TEXT, up INTEGER, down INTEGER);
        CREATE TABLE client_hwids (sub_id TEXT, hwid_hash TEXT);
        """
    )
    conn.executemany(
        "INSERT INTO clients VALUES (?,?,?)",
        [(1, "alice", "s1"), (2, "bob", "s2"), (3, "carol", "s3")],
    )
    conn.executemany(
        "INSERT INTO inbounds VALUES (?,?,?,?)",
        [(1, 443, "vless", "reality"), (2, 1488, "vless", "direct")],
    )
    conn.executemany(
        "INSERT INTO settings VALUES (?,?,?)",
        [(1, "webPort", "2053"), (2, "subPort", "2096")],
    )
    conn.execute("INSERT INTO client_traffics VALUES ('alice', 100, 200)")
    conn.execute("INSERT INTO client_hwids VALUES ('s1', 'hw1')")
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def db_pair(tmp_path):
    base = _base_db(tmp_path)
    a = str(tmp_path / "a.db")
    b = str(tmp_path / "b.db")
    shutil.copy2(base, a)
    shutil.copy2(base, b)

    conn = sqlite3.connect(b)
    conn.execute("DELETE FROM clients WHERE id=2")
    conn.execute("INSERT INTO clients VALUES (4, 'dave', 's4')")
    conn.execute("INSERT INTO inbounds VALUES (3, 8080, 'vmess', 'ws')")
    conn.execute("UPDATE settings SET value='9999' WHERE key='webPort'")
    conn.execute("DELETE FROM settings WHERE key='subPort'")
    conn.execute("INSERT INTO settings VALUES (3, 'subEnable', 'true')")
    conn.execute("INSERT INTO client_traffics VALUES ('dave', 5, 6)")
    conn.execute("CREATE TABLE extra (x INTEGER)")
    conn.commit()
    conn.close()
    return a, b


def test_compare_identical_returns_no_diffs(tmp_path):
    base = _base_db(tmp_path)
    a = str(tmp_path / "a.db")
    b = str(tmp_path / "b.db")
    shutil.copy2(base, a)
    shutil.copy2(base, b)
    res = db_diff.compare(a, b)
    assert res["clients"] == {"only_a": [], "only_b": []}
    assert res["inbounds"] == {"only_a": [], "only_b": []}
    assert res["settings"] == {"only_a": [], "only_b": [], "changed": []}
    assert res["tables"] == {"only_a": [], "only_b": []}
    assert res["counts"] == {}


def test_diff_clients(db_pair):
    res = db_diff.compare(*db_pair)
    assert res["clients"]["only_a"] == ["bob"]
    assert res["clients"]["only_b"] == ["dave"]


def test_diff_inbounds(db_pair):
    res = db_diff.compare(*db_pair)
    assert res["inbounds"]["only_a"] == []
    assert res["inbounds"]["only_b"] == [(8080, "vmess")]


def test_diff_settings_changed_value(db_pair):
    res = db_diff.compare(*db_pair)
    assert ("webPort", "2053", "9999") in res["settings"]["changed"]


def test_diff_settings_keys(db_pair):
    res = db_diff.compare(*db_pair)
    assert res["settings"]["only_a"] == ["subPort"]
    assert res["settings"]["only_b"] == ["subEnable"]


def test_diff_tables(db_pair):
    res = db_diff.compare(*db_pair)
    assert res["tables"]["only_a"] == []
    assert res["tables"]["only_b"] == ["extra"]


def test_diff_counts(db_pair):
    res = db_diff.compare(*db_pair)
    assert res["counts"]["client_traffics"] == {"a": 1, "b": 2}
    assert "clients" not in res["counts"]


def test_compare_structure_has_all_sections(db_pair):
    res = db_diff.compare(*db_pair)
    assert set(res) == {"clients", "inbounds", "settings", "tables", "counts"}


def test_compare_does_not_modify_files(db_pair, tmp_path):
    a, b = db_pair
    with open(a, "rb") as f:
        before_a = f.read()
    with open(b, "rb") as f:
        before_b = f.read()
    db_diff.compare(a, b)
    with open(a, "rb") as f:
        assert f.read() == before_a
    with open(b, "rb") as f:
        assert f.read() == before_b


def test_print_report_smoke(db_pair, capsys):
    a, b = db_pair
    db_diff.print_report(a, b, db_diff.compare(a, b))
    out = capsys.readouterr().out
    assert "СРАВНЕНИЕ БД" in out
    assert "Итог:" in out

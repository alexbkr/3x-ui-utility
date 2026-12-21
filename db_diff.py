#!/usr/bin/env python3
import sqlite3
import sys


def _attach(conn, db_a, db_b):
    try:
        conn.execute("ATTACH DATABASE ? AS a", (f"file:{db_a}?mode=ro",))
    except Exception as err:
        print(f"Не удалось открыть базу данных 1 ({type(err).__name__}): {err}")
        sys.exit(-1)
    try:
        conn.execute("ATTACH DATABASE ? AS b", (f"file:{db_b}?mode=ro",))
    except Exception as err:
        print(f"Не удалось открыть базу данных 2 ({type(err).__name__}): {err}")
        sys.exit(-2)


def diff_clients(conn):
    only_a = [r[0] for r in conn.execute(
        "SELECT email FROM a.clients EXCEPT SELECT email FROM b.clients")]
    only_b = [r[0] for r in conn.execute(
        "SELECT email FROM b.clients EXCEPT SELECT email FROM a.clients")]
    return {"only_a": only_a, "only_b": only_b}


def diff_inbounds(conn):
    only_a = conn.execute(
        "SELECT port, protocol FROM a.inbounds EXCEPT SELECT port, protocol FROM b.inbounds"
    ).fetchall()
    only_b = conn.execute(
        "SELECT port, protocol FROM b.inbounds EXCEPT SELECT port, protocol FROM a.inbounds"
    ).fetchall()
    return {"only_a": only_a, "only_b": only_b}


def diff_settings(conn):
    only_a = [r[0] for r in conn.execute(
        "SELECT key FROM a.settings EXCEPT SELECT key FROM b.settings")]
    only_b = [r[0] for r in conn.execute(
        "SELECT key FROM b.settings EXCEPT SELECT key FROM a.settings")]
    changed = conn.execute(
        """SELECT a.key, a.value, b.value
           FROM a.settings a JOIN b.settings b ON b.key = a.key
           WHERE a.value IS NOT b.value"""
    ).fetchall()
    return {"only_a": only_a, "only_b": only_b, "changed": changed}


def diff_tables(conn):
    only_a = [r[0] for r in conn.execute(
        """SELECT name FROM a.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'
           EXCEPT
           SELECT name FROM b.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'""")]
    only_b = [r[0] for r in conn.execute(
        """SELECT name FROM b.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'
           EXCEPT
           SELECT name FROM a.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'""")]
    return {"only_a": only_a, "only_b": only_b}


def diff_counts(conn):
    tables = [r[0] for r in conn.execute(
        """SELECT name FROM a.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'
           INTERSECT
           SELECT name FROM b.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'""")]
    out = {}
    for t in tables:
        a_n = conn.execute(f'SELECT COUNT(*) FROM a."{t}"').fetchone()[0]
        b_n = conn.execute(f'SELECT COUNT(*) FROM b."{t}"').fetchone()[0]
        if a_n != b_n:
            out[t] = {"a": a_n, "b": b_n}
    return out


def compare(db_a, db_b):
    conn = sqlite3.connect(":memory:")
    try:
        _attach(conn, db_a, db_b)
        return {
            "clients": diff_clients(conn),
            "inbounds": diff_inbounds(conn),
            "settings": diff_settings(conn),
            "tables": diff_tables(conn),
            "counts": diff_counts(conn),
        }
    finally:
        conn.close()


def _short(v, limit=80):
    s = " ".join(str(v).split())
    return s if len(s) <= limit else s[:limit] + "…"


def print_report(db_a, db_b, res):
    print("\n---------------- СРАВНЕНИЕ БД ----------------")
    print(f"A: {db_a}")
    print(f"B: {db_b}")

    c = res["clients"]
    print("\n[Клиенты]")
    if c["only_a"]:
        print(f"  только в A: {', '.join(c['only_a'])}")
    if c["only_b"]:
        print(f"  только в B: {', '.join(c['only_b'])}")
    if not c["only_a"] and not c["only_b"]:
        print("  различий нет")

    i = res["inbounds"]
    print("\n[Инбаунды (порт/протокол)]")
    if i["only_a"]:
        print("  только в A: " + ", ".join(f"{p}/{pr}" for p, pr in i["only_a"]))
    if i["only_b"]:
        print("  только в B: " + ", ".join(f"{p}/{pr}" for p, pr in i["only_b"]))
    if not i["only_a"] and not i["only_b"]:
        print("  различий нет")

    s = res["settings"]
    print("\n[Настройки (settings)]")
    if s["only_a"]:
        print(f"  только в A: {', '.join(s['only_a'])}")
    if s["only_b"]:
        print(f"  только в B: {', '.join(s['only_b'])}")
    for k, va, vb in s["changed"]:
        print(f"  различается '{k}': A={_short(va)} / B={_short(vb)}")
    if not s["only_a"] and not s["only_b"] and not s["changed"]:
        print("  различий нет")

    t = res["tables"]
    print("\n[Таблицы]")
    if t["only_a"]:
        print(f"  только в A: {', '.join(t['only_a'])}")
    if t["only_b"]:
        print(f"  только в B: {', '.join(t['only_b'])}")
    if not t["only_a"] and not t["only_b"]:
        print("  различий нет")

    n = res["counts"]
    print("\n[Количество строк]")
    if n:
        for table, v in sorted(n.items()):
            print(f"  {table}: A={v['a']} / B={v['b']}")
    else:
        print("  различий нет")

    total = sum(len(x) for x in (c["only_a"], c["only_b"], i["only_a"], i["only_b"],
                                 s["only_a"], s["only_b"], s["changed"],
                                 t["only_a"], t["only_b"], n))
    print(f"\nИтог: {total} различий.")


def main():
    if len(sys.argv) < 3:
        print("Использование: db_diff.py <db_a> <db_b>")
        sys.exit(2)
    print_report(sys.argv[1], sys.argv[2], compare(sys.argv[1], sys.argv[2]))


if __name__ == "__main__":
    main()

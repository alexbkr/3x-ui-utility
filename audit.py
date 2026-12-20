#!/usr/bin/env python3
import sqlite3
import sys


def _open_ro(db_path):
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


def orphan_hwids(conn):
    rows = conn.execute(
        """SELECT h.sub_id, COUNT(*)
           FROM client_hwids h
           LEFT JOIN clients c ON c.sub_id = h.sub_id
           WHERE c.id IS NULL
           GROUP BY h.sub_id"""
    ).fetchall()
    return [{"sub_id": s, "devices": n} for s, n in rows]


def dead_clients(conn):
    rows = conn.execute(
        """SELECT c.email, GROUP_CONCAT(i.port), GROUP_CONCAT(i.enable)
           FROM clients c
           JOIN client_inbounds ci ON ci.client_id = c.id
           JOIN inbounds i ON i.id = ci.inbound_id
           WHERE c.enable = 1
           GROUP BY c.id
           HAVING SUM(i.enable) = 0"""
    ).fetchall()
    return [{"email": e, "ports": p, "inbound_enable": en} for e, p, en in rows]


def clients_json_sync(conn):
    out = []
    for email, in conn.execute(
        """SELECT c.email FROM clients c
           WHERE c.email NOT IN (
               SELECT json_extract(je.value,'$.email')
               FROM inbounds,
                    json_each(CASE WHEN json_valid(inbounds.settings)
                                   THEN inbounds.settings ELSE '[]' END, '$.clients') je
               WHERE json_extract(je.value,'$.email') IS NOT NULL)"""
    ).fetchall():
        out.append({"kind": "no_inbound", "email": email})
    for email, in conn.execute(
        """SELECT DISTINCT json_extract(je.value,'$.email')
           FROM inbounds,
                json_each(CASE WHEN json_valid(inbounds.settings)
                               THEN inbounds.settings ELSE '[]' END, '$.clients') je
           WHERE json_extract(je.value,'$.email') NOT IN (SELECT email FROM clients)"""
    ).fetchall():
        out.append({"kind": "not_in_table", "email": email})
    for email, tbl, js in conn.execute(
        """SELECT c.email, c.enable, json_extract(je.value,'$.enable')
           FROM clients c
           JOIN inbounds i
           JOIN json_each(CASE WHEN json_valid(i.settings)
                               THEN i.settings ELSE '[]' END, '$.clients') je
           WHERE json_extract(je.value,'$.email') = c.email
             AND c.enable != json_extract(je.value,'$.enable')"""
    ).fetchall():
        out.append({"kind": "enable_mismatch", "email": email, "table": tbl, "json": js})
    return out


def duplicate_ports(conn):
    rows = conn.execute(
        """SELECT port, protocol, COUNT(*)
           FROM inbounds GROUP BY port, protocol HAVING COUNT(*) > 1"""
    ).fetchall()
    return [{"port": p, "protocol": pr, "count": n} for p, pr, n in rows]


def invalid_json(conn):
    out = []
    for iid, field in conn.execute(
        """SELECT id, 'settings' FROM inbounds WHERE NOT json_valid(settings)
           UNION ALL
           SELECT id, 'stream_settings' FROM inbounds WHERE NOT json_valid(stream_settings)"""
    ).fetchall():
        out.append({"id": iid, "field": field})
    for key, in conn.execute(
        "SELECT key FROM settings WHERE key='xrayTemplateConfig' AND NOT json_valid(value)"
    ).fetchall():
        out.append({"field": f"settings.{key}"})
    return out


def expired_enabled(conn):
    rows = conn.execute(
        """SELECT email, expiry_time FROM clients
           WHERE enable = 1 AND expiry_time > 0
             AND expiry_time < strftime('%s','now') * 1000"""
    ).fetchall()
    return [{"email": e, "expiry": ex} for e, ex in rows]


def negative_counters(conn):
    rows = conn.execute(
        "SELECT email, up, down FROM client_traffics WHERE up < 0 OR down < 0"
    ).fetchall()
    return [{"email": e, "up": u, "down": d} for e, u, d in rows]


def fk_orphans(conn):
    out = []
    for email, in conn.execute(
        """SELECT ct.email FROM client_traffics ct
           LEFT JOIN clients c ON c.email = ct.email WHERE c.id IS NULL"""
    ).fetchall():
        out.append({"kind": "client_traffics", "email": email})
    for cid, iid in conn.execute(
        """SELECT ci.client_id, ci.inbound_id FROM client_inbounds ci
           LEFT JOIN clients c ON c.id = ci.client_id
           LEFT JOIN inbounds i ON i.id = ci.inbound_id
           WHERE c.id IS NULL OR i.id IS NULL"""
    ).fetchall():
        out.append({"kind": "client_inbounds", "client_id": cid, "inbound_id": iid})
    return out


def empty_inbounds(conn):
    out = []
    for iid, port, proto, enable in conn.execute(
        """SELECT i.id, i.port, i.protocol, i.enable FROM inbounds i
           WHERE NOT EXISTS (SELECT 1 FROM client_inbounds ci WHERE ci.inbound_id = i.id)"""
    ).fetchall():
        out.append({"kind": "no_clients", "id": iid, "port": port,
                    "protocol": proto, "enable": enable})
    for iid, port in conn.execute(
        """SELECT i.id, i.port FROM inbounds i
           WHERE i.enable = 1 AND NOT EXISTS (
               SELECT 1 FROM client_inbounds ci
               JOIN clients c ON c.id = ci.client_id
               WHERE ci.inbound_id = i.id AND c.enable = 1)"""
    ).fetchall():
        out.append({"kind": "no_enabled_clients", "id": iid, "port": port})
    return out


CHECKS = [
    ("Устройства-сироты (client_hwids)", orphan_hwids),
    ("Клиенты на выключенных инбаундах", dead_clients),
    ("Рассинхрон clients ↔ JSON", clients_json_sync),
    ("Дубли портов", duplicate_ports),
    ("Битый JSON", invalid_json),
    ("Просрочен, но включён", expired_enabled),
    ("Отрицательные счётчики трафика", negative_counters),
    ("Сироты по внешним ключам", fk_orphans),
    ("Инбаунд без клиентов", empty_inbounds),
]


def collect(conn):
    return [(name, fn(conn)) for name, fn in CHECKS]


def print_report(conn):
    print("\n---------------- АУДИТ ЦЕЛОСТНОСТИ ----------------")
    total = 0
    flagged = 0
    for name, problems in collect(conn):
        if problems:
            flagged += 1
            total += len(problems)
            print(f"[!]  {name} — {len(problems)}:")
            for p in problems:
                print("     " + ", ".join(f"{k}={v}" for k, v in p.items()))
        else:
            print(f"[OK]  {name}")
    print(f"Итог: {total} проблем в {flagged} проверках.")


def main(db_path):
    conn = _open_ro(db_path)
    try:
        print_report(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Использование: audit.py <db>")
        sys.exit(2)
    main(sys.argv[1])

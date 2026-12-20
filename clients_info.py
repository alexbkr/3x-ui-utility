#!/usr/bin/env python3
import sqlite3
import json
import sys
import datetime


def _fmt_ts(ms):
    """Unix-миллисекунды -> читаемая дата, либо '—'"""
    if not ms:
        return '—'
    return datetime.datetime.fromtimestamp(ms / 1000).strftime('%Y-%m-%d %H:%M')


def extract_last_ip(ips_json):
    """Извлекает последний IP из JSON-колонки ips (IP может быть обёрнут в [...])"""
    if not ips_json:
        return None
    try:
        entries = json.loads(ips_json)
    except (ValueError, TypeError):
        return None
    if not entries:
        return None
    last = max(entries, key=lambda e: e.get('timestamp', 0))
    ip = last.get('ip', '')
    return ip.strip('[]') if ip else None


def query_clients(conn):
    """Подробная информация по клиентам: активность, устройства, последний IP"""
    rows = conn.execute(
        """
        SELECT c.id, c.email, ct.last_online,
               h.hwid_hash, h.first_seen, h.last_seen,
               h.user_agent, h.device_os, h.os_version, h.device_model,
               i.ips
        FROM clients c
        LEFT JOIN client_traffics ct   ON ct.email = c.email
        LEFT JOIN client_hwids h       ON h.sub_id = c.sub_id
        LEFT JOIN inbound_client_ips i ON i.client_email = c.email
        ORDER BY c.id, h.last_seen DESC
        """
    ).fetchall()

    clients = []
    cur = None
    for row in rows:
        cid, email, last_online, hwid, first_seen, last_seen, ua, os, os_ver, model, ips = row
        if cur is None or cur['id'] != cid:
            cur = {'id': cid, 'email': email, 'last_online': last_online,
                   'last_ip': extract_last_ip(ips), 'devices': []}
            clients.append(cur)
        if model or os:
            cur['devices'].append({
                'hwid_hash': hwid, 'first_seen': first_seen, 'last_seen': last_seen,
                'user_agent': ua, 'device_os': os, 'os_version': os_ver, 'device_model': model,
            })
    return clients


def show_clients(db_path):
    """Печатает подробную информацию по клиентам"""
    conn = sqlite3.connect(db_path)
    try:
        clients = query_clients(conn)
    finally:
        conn.close()

    if not clients:
        print("\n[!] Клиентов в базе нет.")
        return

    print("\n---------------- КЛИЕНТЫ ----------------")
    for c in clients:
        last_ip = c['last_ip'] or '—'
        print(f"\n---> \033[1;33m{c['email']}\033[0m (id={c['id']})")
        print(f"     Последний раз онлайн: {_fmt_ts(c['last_online'])}")
        print(f"     Последний IP: {last_ip}")
        if c['devices']:
            print(f"     Устройства ({len(c['devices'])}):")
            for d in c['devices']:
                os_line = f"{d['device_os'] or ''} {d['os_version'] or ''}".strip()
                label = d['device_model'] or 'неизвестно'
                line = f"       - {label}" + (f" ({os_line})" if os_line else "")
                line += f" — последний вход {_fmt_ts(d['last_seen'])}"
                print(line)
        else:
            print("     Устройства: (нет)")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Использование: clients_info.py <db>")
        sys.exit(2)
    show_clients(sys.argv[1])

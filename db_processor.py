#!/usr/bin/env python3
import sqlite3
import json
import re
import sys
import ipaddress
import subprocess
from collections import defaultdict

# Регулярки для поиска IP в сыром тексте/JSON
IPV4_REGEX = r'\b(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\b'

IPV6_REGEX = (
    r'(?<![\da-fA-F:.])(?:'
    r'(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}'
    r'|(?:[0-9a-fA-F]{1,4}:){1,7}:'
    r'|(?:[0-9a-fA-F]{1,4}:){1,6}:[0-9a-fA-F]{1,4}'
    r'|(?:[0-9a-fA-F]{1,4}:){1,5}(?::[0-9a-fA-F]{1,4}){1,2}'
    r'|(?:[0-9a-fA-F]{1,4}:){1,4}(?::[0-9a-fA-F]{1,4}){1,3}'
    r'|(?:[0-9a-fA-F]{1,4}:){1,3}(?::[0-9a-fA-F]{1,4}){1,4}'
    r'|(?:[0-9a-fA-F]{1,4}:){1,2}(?::[0-9a-fA-F]{1,4}){1,5}'
    r'|[0-9a-fA-F]{1,4}:(?::[0-9a-fA-F]{1,4}){1,6}'
    r'|:(?::[0-9a-fA-F]{1,4}){1,7}'
    r'|::'
    r')(?![\da-fA-F:.])'
)

IGNORE_IPS = {'127.0.0.1', '0.0.0.0', '::1', '::', 'localhost', '255.255.255.0'}


def get_ip_version(ip_str):
    """Возвращает 4 или 6 для адреса, иначе None"""
    try:
        ip = ipaddress.ip_address(ip_str)
        if ip.is_loopback or ip.is_unspecified or ip.is_multicast:
            return None
        return ip.version
    except ValueError:
        return None


def _ip_sort_key(ip):
    """Ключ сортировки ip: сначала протокол, затем значение"""
    addr = ipaddress.ip_address(ip)
    return (addr.version, int(addr))


def find_ips_in_text(text):
    """Находит публичные ipv4 b ipv6 в строке. Возвращает множество адресов"""
    if not text:
        return set()
    found = set()
    for match in re.findall(IPV4_REGEX, text) + re.findall(IPV6_REGEX, text):
        if match not in IGNORE_IPS and get_ip_version(match):
            found.add(match)
    return found


def discover_ips(conn):
    """Возвращает {ip: [описания, где найден]}"""
    cursor = conn.cursor()
    found_ips = defaultdict(list)

    # 1. таблица inbounds
    cursor.execute("SELECT id, remark, port, listen, share_addr, settings, stream_settings FROM inbounds")
    for inb_id, remark, port, listen, share_addr, settings, stream_settings in cursor.fetchall():
        desc_prefix = f"Inbound #{inb_id} '{remark}' (порт {port})"

        for ip in find_ips_in_text(listen):
            found_ips[ip].append(f"{desc_prefix} -> Поле 'listen' (прослушиваемый интерфейс)")

        for ip in find_ips_in_text(share_addr):
            found_ips[ip].append(f"{desc_prefix} -> Поле 'share_addr' (доп адреса, куда стучится клиент)")

        try:
            stream_data = json.loads(stream_settings)
            ext_proxies = stream_data.get('externalProxy', [])
            for idx, proxy in enumerate(ext_proxies):
                dest = proxy.get('dest', '')
                if get_ip_version(dest):
                    found_ips[dest].append(f"{desc_prefix} -> External Proxy / shared_addr #{idx + 1}")
        except Exception:
            pass

        for ip in find_ips_in_text(settings) | find_ips_in_text(stream_settings):
            if not any(desc_prefix in d for d in found_ips[ip]):
                found_ips[ip].append(f"{desc_prefix} -> Внутри настроек JSON (settings/stream_settings)")

    # 2. Таблица settings
    cursor.execute("SELECT id, key, value FROM settings")
    for s_id, key, val in cursor.fetchall():
        for ip in find_ips_in_text(val):
            found_ips[ip].append(f"Настройки панели (таблица settings) -> ключ '{key}'")

    return dict(found_ips)


def search_for_ips(conn, old_ips):
    """Ищет в БД только адреса из сетевых интерфейсов (ip a)"""
    old_set = set(old_ips)
    return {ip: locs for ip, locs in discover_ips(conn).items() if ip in old_set}


def build_replacement_map(found_ips, new_ipv4_list, new_ipv6_list):
    """Автосопоставление старых адресов с новыми"""
    replacement_map = {}
    unmatched = []

    for new_list, version in ((new_ipv4_list, 4), (new_ipv6_list, 6)):
        old_ips = sorted(
            (ip for ip in found_ips if get_ip_version(ip) == version),
            key=_ip_sort_key,
        )
        new_list = sorted(new_list, key=_ip_sort_key)

        if not old_ips:
            continue
        if not new_list:
            unmatched.extend(old_ips)
            continue

        for i, old_ip in enumerate(old_ips):
            new_ip = new_list[min(i, len(new_list) - 1)]
            replacement_map[old_ip] = new_ip

    return replacement_map, unmatched


def replace_ips_in_str(text, replacement_map):
    """Заменяет старые IP на новые в строке"""
    if not text:
        return text
    for old_ip, new_ip in replacement_map.items():
        text = re.sub(r'(?<![0-9a-fA-F:.])' + re.escape(old_ip) + r'(?![0-9a-fA-F:.])', new_ip, text)
    return text


def apply_replacements(conn, replacement_map):
    """Применяет замены IP ко всем полям inbounds и settings"""
    if not replacement_map:
        return []

    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN")

        cursor.execute("SELECT id, listen, share_addr, settings, stream_settings FROM inbounds")
        for inb_id, listen, share_addr, settings, stream_settings in cursor.fetchall():
            cursor.execute(
                "UPDATE inbounds SET listen=?, share_addr=?, settings=?, stream_settings=? WHERE id=?",
                (
                    replace_ips_in_str(listen, replacement_map),
                    replace_ips_in_str(share_addr, replacement_map),
                    replace_ips_in_str(settings, replacement_map),
                    replace_ips_in_str(stream_settings, replacement_map),
                    inb_id,
                ),
            )

        cursor.execute("SELECT id, value FROM settings")
        for s_id, value in cursor.fetchall():
            cursor.execute(
                "UPDATE settings SET value=? WHERE id=?",
                (replace_ips_in_str(value, replacement_map), s_id),
            )

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return list(replacement_map.items())


def migrate(db_path, old_ipv4_list, old_ipv6_list, new_ipv4_list, new_ipv6_list):
    conn = sqlite3.connect(db_path)
    try:
        found_ips = search_for_ips(conn, set(old_ipv4_list) | set(old_ipv6_list))

        if not found_ips:
            print("\n[!] Ни один из указанных старых адресов не найден в базе данных.")
            return

        print("\n---------------- НАЙДЕННЫЕ АДРЕСА СТАРОГО СЕРВЕРА ----------------")
        for old_ip in sorted(found_ips, key=_ip_sort_key):
            print(f"\n---> \033[1;33m{old_ip}\033[0m")
            for loc in found_ips[old_ip]:
                print(f"     - {loc}")

        replacement_map, unmatched = build_replacement_map(
            found_ips, new_ipv4_list, new_ipv6_list
        )

        print("\n---------------- СОПОСТАВЛЕНИЕ ----------------")
        for old_ip in sorted(replacement_map, key=_ip_sort_key):
            print(f"[MAP] {old_ip}  ===>  {replacement_map[old_ip]}")
        for old_ip in sorted(unmatched, key=_ip_sort_key):
            print(f"[ПРОПУСК] {old_ip} — на новом сервере нет адресов IPv{get_ip_version(old_ip)}")

        if not replacement_map:
            print("\nЗамен не будет — база данных осталась без изменений.")
            return

        print("\n---------------- ВЫПОЛНЕНИЕ ЗАМЕНЫ ----------------")
        applied = apply_replacements(conn, replacement_map)

        for old, new in applied:
            print(f"[OK] {old}  ===>  {new}")
        print("\nБаза данных успешно обновлена!")
    finally:
        conn.close()


def validate_host(host):
    try:
        ipaddress.ip_address(host.strip())
        return True
    except ValueError:
        pass
    if not host.strip() or len(host.strip()) > 253:
        return False
    return bool(re.fullmatch(
        r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*',
        host.strip(),
    ))


def validate_port(port):
    try:
        return 1 <= int(port) <= 65535
    except (ValueError, TypeError):
        return False


def classify_ssh_error(stderr):
    if "Permission denied" in stderr:
        return "Неверное имя пользователя или ключ."
    if "Connection refused" in stderr:
        return "SSH-порт закрыт или sshd не запущен."
    if "timed out" in stderr or "Operation timed out" in stderr:
        return "Таймаут подключения."
    if "No route to host" in stderr:
        return "Хост недоступен."
    if "Name or service not known" in stderr or "Could not resolve hostname" in stderr:
        return "Не удалось разрешить хост."
    return "Не удалось подключиться по SSH."


def ssh_check(host, port, user):
    """Возвращает (ok, сообщение об ошибке или None)"""
    if not validate_host(host):
        return False, "Неверный IP или домен."
    if not validate_port(port):
        return False, "Неверный порт (нужно 1-65535)."
    if not user:
        return False, "Неверное имя пользователя."
    try:
        proc = subprocess.run(
            ["ssh", "-p", str(port), "-o", "ConnectTimeout=30",
             "-o", "ConnectionAttempts=1", f"{user}@{host}", "exit 0"],
            capture_output=True, text=True, timeout=40,
        )
    except subprocess.TimeoutExpired:
        return False, "Таймаут подключения."
    except FileNotFoundError:
        return False, "Не найден ssh."
    if proc.returncode == 0:
        return True, None
    return False, classify_ssh_error(proc.stderr)


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "check":
        if len(sys.argv) < 5:
            print("Использование: db_processor.py check <host> <port> <user>")
            sys.exit(2)
        ok, msg = ssh_check(sys.argv[2], sys.argv[3], sys.argv[4])
        if ok:
            print("Подключение OK.")
            sys.exit(0)
        print(msg)
        sys.exit(1)

    if len(sys.argv) < 6:
        print("Использование: db_processor.py <db> <старые_v4> <старые_v6> <новые_v4> <новые_v6>")
        print("  (адреса через запятую; пустая строка — нет адресов этого семейства)")
        sys.exit(2)
    db_file = sys.argv[1]
    old_v4 = sys.argv[2].split(',') if sys.argv[2] else []
    old_v6 = sys.argv[3].split(',') if sys.argv[3] else []
    new_v4 = sys.argv[4].split(',') if sys.argv[4] else []
    new_v6 = sys.argv[5].split(',') if sys.argv[5] else []
    migrate(db_file, old_v4, old_v6, new_v4, new_v6)

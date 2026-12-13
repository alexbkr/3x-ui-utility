#!/usr/bin/env bash
# =============================================================================
# Демо: показать интерфейсный поиск + замену на КОПИИ реальной БД (оригинал не трогаем).
#
# Запуск (из папки проекта):
#   ./demo.sh                                                     # x-ui-second.db, примерные адреса
#   ./demo.sh x-ui-first.db "135.136.188.143" "2a0c:5d00:3001::20d3:6cf0" "203.0.113.5" "2a01:ecc0:c00:999::2"
#   ./demo.sh <db> <старые_v4> <старые_v6> <новые_v4> <новые_v6>
#
# Адреса — через запятую. Сопоставление адресов — автоматическое (1:1, лишние старые —
# на последний новый). Для реальной миграции используйте script.sh.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

SRC_DB="${1:-$SCRIPT_DIR/x-ui-second.db}"
OLD_IPV4="${2:-1.2.3.4,4.3.2.1}"
OLD_IPV6="${3:-2a01:ecc0:c00:187::2}"
NEW_IPV4="${4:-203.0.113.5,203.0.113.6}"
NEW_IPV6="${5:-2a01:ecc0:c00:999::2}"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'

if [ ! -f "$SRC_DB" ]; then
    echo -e "${RED}Ошибка: файл '$SRC_DB' не найден.${NC}" >&2
    exit 1
fi

DEMO_DB="/tmp/x-ui-demo-$$.db"
trap 'rm -f "$DEMO_DB" "$DEMO_DB-wal" "$DEMO_DB-shm"' EXIT
cp "$SRC_DB" "$DEMO_DB"

# Показать, где в БД встречаются указанные адреса (search_for_ips)
search() {
    local ips="$1"
    PYTHONPATH="$SCRIPT_DIR" python3 - "$DEMO_DB" "$ips" <<'PY'
import sys, sqlite3
import db_processor as dbp
db, ips = sys.argv[1], sys.argv[2]
ip_list = [i for i in ips.split(',') if i]
conn = sqlite3.connect(db)
found = dbp.search_for_ips(conn, ip_list)
conn.close()
if not found:
    print("  (адреса не найдены)")
for ip in sorted(found):
    for loc in found[ip]:
        print(f"  {ip}  <-  {loc}")
PY
}

echo -e "${YELLOW}=== ДО (где встречаются СТАРЫЕ адреса) ===${NC}"
search "$OLD_IPV4,$OLD_IPV6"

echo
echo -e "${YELLOW}=== ЗАПУСК db_processor.py ===${NC}"
echo -e "    старые IPv4: ${GREEN}$OLD_IPV4${NC}"
echo -e "    старые IPv6: ${GREEN}$OLD_IPV6${NC}"
echo -e "    новые IPv4: ${GREEN}$NEW_IPV4${NC}"
echo -e "    новые IPv6: ${GREEN}$NEW_IPV6${NC}"
echo

python3 "$SCRIPT_DIR/db_processor.py" "$DEMO_DB" "$OLD_IPV4" "$OLD_IPV6" "$NEW_IPV4" "$NEW_IPV6"

echo
echo -e "${YELLOW}=== ПОСЛЕ (где встречаются НОВЫЕ адреса) ===${NC}"
search "$NEW_IPV4,$NEW_IPV6"

echo
echo -e "${GREEN}Готово. Демо-копия '$DEMO_DB' удалена, оригинал '$SRC_DB' не изменён.${NC}"

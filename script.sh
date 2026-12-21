#!/usr/bin/env bash
set -euo pipefail

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DB_PATH="/etc/x-ui/x-ui.db"
MIGRATE_DB="/tmp/x-ui-migrate-$$.db"
trap 'rm -f "$MIGRATE_DB" "$MIGRATE_DB-wal" "$MIGRATE_DB-shm"' EXIT

# Флаг --dry-run: пройти весь путь, но НИЧЕГО не записывать на новый сервер.
DRY_RUN=0
case "${1:-}" in
    --dry-run|-n|--noop)
        DRY_RUN=1
        shift
        ;;
esac

# Проверки и подготовка окружения
if [ "$(id -u)" -ne 0 ]; then
    echo -e "${RED}Запустите от root (sudo).${NC}"
    exit 1
fi

export DEBIAN_FRONTEND=noninteractive

if ! command -v systemctl >/dev/null 2>&1; then
    echo -e "${RED}Не найден systemctl — нужен systemd (Ubuntu).${NC}"
    exit 1
fi

install_if_missing() {
    local cmd="$1" pkg="$2"
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo -e "  ${YELLOW}Не найден '$cmd' — устанавливаю '$pkg'...${NC}"
        apt-get install -y "$pkg"
    fi
}

for _cmd in python3 sqlite3 ssh scp ip ping; do
    if ! command -v "$_cmd" >/dev/null 2>&1; then
        echo -e "${YELLOW}Обновляю список пакетов (apt-get update)...${NC}"
        apt-get update -qq
        break
    fi
done

install_if_missing python3 python3
install_if_missing sqlite3 sqlite3
install_if_missing ssh    openssh-client
install_if_missing scp    openssh-client
install_if_missing ip     iproute2
install_if_missing ping   iputils-ping

if [ ! -f "$SCRIPT_DIR/db_processor.py" ] || [ ! -f "$SCRIPT_DIR/clients_info.py" ] || [ ! -f "$SCRIPT_DIR/audit.py" ] || [ ! -f "$SCRIPT_DIR/db_diff.py" ]; then
    echo -e "${RED}Не найдены db_processor.py / clients_info.py / audit.py / db_diff.py рядом со скриптом (в $SCRIPT_DIR).${NC}"
    exit 1
fi


# Миграция на другой сервер
do_migrate() {
    read -p "IP или домен НОВОГО сервера: " NEW_HOST
    read -p "SSH порт нового сервера [22]: " NEW_PORT;  NEW_PORT=${NEW_PORT:-22}
    read -p "SSH пользователь [root]: " NEW_USER;        NEW_USER=${NEW_USER:-root}

    if [ "$DRY_RUN" -eq 1 ]; then
        echo -e "${YELLOW}=== Миграция — РЕЖИМ DRY-RUN (на новый сервер ничего не пишется) ===${NC}"
    fi

    # [1/6] Адреса старого сервера (локально)
    echo -e "\n${YELLOW}[1/6] Читаю адреса старого сервера (локальные интерфейсы)...${NC}"
    OLD_IPV4_CSV=$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | sort -u | paste -sd, -)
    OLD_IPV6_CSV=$(ip -6 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | grep -v '^fe80:' | sort -u | paste -sd, -)
    echo "  IPv4: ${OLD_IPV4_CSV:-—}"
    echo "  IPv6: ${OLD_IPV6_CSV:-—}"

    # [2/6] Адреса нового сервера (по SSH) + проверка ping/ping6
    echo -e "\n${YELLOW}[2/6] Сканирую и проверяю адреса нового сервера...${NC}"
    NEW_SCAN=$(ssh -p "$NEW_PORT" "${NEW_USER}@${NEW_HOST}" 'bash -s' <<'REMOTE'
V4=(); V6=()
for ip in $(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | sort -u); do
    ping -4 -I "$ip" -c 1 -W 2 1.1.1.1 >/dev/null 2>&1 && V4+=("$ip")
done
for ip in $(ip -6 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | grep -v '^fe80:' | sort -u); do
    ping -6 -I "$ip" -c 1 -W 2 2606:4700:4700::1111 >/dev/null 2>&1 && V6+=("$ip")
done
printf 'V4=%s\nV6=%s\n' "$(IFS=,; echo "${V4[*]}")" "$(IFS=,; echo "${V6[*]}")"
REMOTE
    )

    NEW_IPV4_CSV=$(printf '%s\n' "$NEW_SCAN" | sed -n 's/^V4=//p')
    NEW_IPV6_CSV=$(printf '%s\n' "$NEW_SCAN" | sed -n 's/^V6=//p')
    echo "  рабочие IPv4: ${NEW_IPV4_CSV:-—}"
    echo "  рабочие IPv6: ${NEW_IPV6_CSV:-—}"

    # [3/6] Снимок локальной БД + замена адресов
    echo -e "\n${YELLOW}[3/6] Снимок БД и замена адресов (db_processor.py)...${NC}"
    sqlite3 "$DB_PATH" ".backup '$MIGRATE_DB'"
    echo "  Снимок БД: $MIGRATE_DB"

    python3 "$SCRIPT_DIR/db_processor.py" \
        "$MIGRATE_DB" "$OLD_IPV4_CSV" "$OLD_IPV6_CSV" "$NEW_IPV4_CSV" "$NEW_IPV6_CSV"

    # [4/6] Подготовка нового сервера и перенос БД
    echo -e "\n${YELLOW}[4/6] Останавливаю x-ui на новом сервере и заливаю БД...${NC}"
    if [ "$DRY_RUN" -eq 1 ]; then
        echo -e "  ${YELLOW}[DRY-RUN] было бы: systemctl stop x-ui + бэкап БД на ${NEW_HOST}${NC}"
        echo -e "  ${YELLOW}[DRY-RUN] было бы: scp $MIGRATE_DB -> ${NEW_USER}@${NEW_HOST}:/etc/x-ui/x-ui.db${NC}"
    else
        ssh -p "$NEW_PORT" "${NEW_USER}@${NEW_HOST}" '
            systemctl stop x-ui || true
            cp -a /etc/x-ui/x-ui.db "/etc/x-ui/x-ui.db.bak_$(date +%F_%T)" 2>/dev/null || true
        '
        scp -P "$NEW_PORT" "$MIGRATE_DB" "${NEW_USER}@${NEW_HOST}:/etc/x-ui/x-ui.db"
    fi

    # [5/6] Перенос сертификатов
    echo -e "\n${YELLOW}[5/6] Перенос сертификатов...${NC}"
    CERT_FILES=$(sqlite3 "$MIGRATE_DB" \
        "SELECT DISTINCT value FROM settings
         WHERE key IN ('webCertFile','webKeyFile','subCertFile','subKeyFile')
           AND value IS NOT NULL AND value != '';" 2>/dev/null || true)

    if [ -n "$CERT_FILES" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            echo -e "  ${YELLOW}[DRY-RUN] было бы: перенос сертификатов:${NC}"
            while IFS= read -r cert; do
                [ -z "$cert" ] && continue
                echo "    - $cert"
            done <<< "$CERT_FILES"
        else
            while IFS= read -r cert; do
                [ -z "$cert" ] && continue
                echo "  $cert"
                ssh -p "$NEW_PORT" "${NEW_USER}@${NEW_HOST}" "mkdir -p '$(dirname "$cert")'"
                if scp -P "$NEW_PORT" "$cert" "${NEW_USER}@${NEW_HOST}:$cert"; then
                    echo "    ${GREEN}скопирован${NC}"
                else
                    echo "    ${RED}НЕ удалось скопировать${NC}"
                fi
            done <<< "$CERT_FILES"
        fi
    else
        echo "  В БД не найдены пути сертификатов — пропускаем."
    fi

    # [6/6] Запуск на новом сервере и отчёт
    echo -e "\n${YELLOW}[6/6] Запускаю x-ui на новом сервере...${NC}"
    if [ "$DRY_RUN" -eq 1 ]; then
        echo -e "  ${YELLOW}[DRY-RUN] было бы: systemctl start x-ui на ${NEW_HOST}${NC}"
    else
        ssh -p "$NEW_PORT" "${NEW_USER}@${NEW_HOST}" "systemctl start x-ui" \
            && echo -e "${GREEN}x-ui запущен на новом сервере.${NC}" \
            || echo -e "${RED}Не удалось запустить x-ui — проверьте вручную.${NC}"
    fi

    if [ "$DRY_RUN" -eq 1 ]; then
        echo -e "\n${YELLOW}=== ОТЧЁТ (симуляция — что было бы в перенесённой БД) ===${NC}"
    else
        echo -e "\n${GREEN}=== ОТЧЁТ (по перенесённой БД) ===${NC}"
    fi
    echo "Инбаунды (порт / listen / share_addr):"
    sqlite3 "$MIGRATE_DB" \
        "SELECT '  - '||remark||' ('||protocol||':'||port||') listen='||COALESCE(listen,'(все)')||' share_addr='||COALESCE(share_addr,'-')
         FROM inbounds WHERE enable=1;" 2>/dev/null || true

    echo "Панель и подписки:"
    sqlite3 "$MIGRATE_DB" \
        "SELECT '  - '||key||' = '||value
         FROM settings WHERE key IN ('webPort','subPort','webCertFile','webKeyFile') ORDER BY key;" 2>/dev/null || true

    if [ "$DRY_RUN" -eq 1 ]; then
        echo -e "\n${YELLOW}[DRY-RUN] Завершено: на новый сервер НИЧЕГО не записано.${NC}"
    else
        echo -e "\n${GREEN}Миграция завершена. Проверьте фаервол (ufw/iptables) на новом сервере.${NC}"
        echo -e "${YELLOW}Не забудьте обновить A-записи доменов на новые IPv4 вручную.${NC}"
    fi
}


# Клиенты (подробно)
do_clients() {
    python3 "$SCRIPT_DIR/clients_info.py" "$DB_PATH"
}


# Аудит целостности
do_audit() {
    python3 "$SCRIPT_DIR/audit.py" "$DB_PATH"
}


# Сравнение двух БД
do_diff() {
    read -p "Путь ко второй БД: " OTHER_DB
    python3 "$SCRIPT_DIR/db_diff.py" "$DB_PATH" "$OTHER_DB"
}


# Меню
while true; do
    echo
    echo -e "${GREEN}=== Утилита 3x-ui ===${NC}"
    if [ "$DRY_RUN" -eq 1 ]; then
        echo -e "${YELLOW}  (DRY-RUN включён — миграция ничего не запишет)${NC}"
    fi
    echo "  1) Миграция на другой сервер"
    echo "  2) Клиенты (подробно)"
    echo "  3) Аудит целостности"
    echo "  4) Сравнить две БД"
    echo "  0) Выход"
    read -p "Выберите действие: " CHOICE
    case "$CHOICE" in
        1) do_migrate ;;
        2) do_clients ;;
        3) do_audit ;;
        4) do_diff ;;
        0) echo "Выход."; exit 0 ;;
        *) echo -e "${RED}Неверный выбор.${NC}" ;;
    esac
done

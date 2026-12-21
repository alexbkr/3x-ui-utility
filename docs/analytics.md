# Аналитика (пункт 3)

## ER-диаграмма предметной области

В диаграмму включены только таблицы, задействованные в проекте.

```mermaid
erDiagram
    CLIENTS ||--o{ CLIENT_TRAFFICS : "email"
    CLIENTS ||--o{ CLIENT_HWIDS : "sub_id"
    CLIENTS ||--o{ CLIENT_INBOUNDS : "client_id"
    CLIENTS ||--o{ INBOUND_CLIENT_IPS : "client_email"
    INBOUNDS ||--o{ CLIENT_INBOUNDS : "inbound_id"
    INBOUNDS ||--o{ CLIENT_TRAFFICS : "inbound_id"

    CLIENTS {
        INTEGER id PK
        TEXT email UK
        TEXT sub_id UK
        TEXT uuid
        INTEGER enable
        INTEGER expiry_time
        INTEGER total_gb
        INTEGER limit_ip
        INTEGER limit_hwid
    }
    CLIENT_TRAFFICS {
        INTEGER id PK
        TEXT email FK
        INTEGER inbound_id FK
        INTEGER up
        INTEGER down
        INTEGER total
        INTEGER expiry_time
        INTEGER last_online
        INTEGER last_sub_fetch
    }
    CLIENT_HWIDS {
        INTEGER id PK
        TEXT sub_id FK
        TEXT hwid_hash
        INTEGER first_seen
        INTEGER last_seen
        TEXT user_agent
        TEXT device_os
        TEXT os_version
        TEXT device_model
    }
    CLIENT_INBOUNDS {
        INTEGER client_id FK
        INTEGER inbound_id FK
        TEXT flow_override
        INTEGER created_at
    }
    INBOUND_CLIENT_IPS {
        INTEGER id PK
        TEXT client_email FK
        TEXT ips
    }
    INBOUNDS {
        INTEGER id PK
        INTEGER port
        TEXT protocol
        TEXT listen
        TEXT share_addr
        TEXT share_addr_strategy
        TEXT settings
        TEXT stream_settings
        TEXT tag
        TEXT remark
        INTEGER enable
    }
    SETTINGS {
        INTEGER id PK
        TEXT key UK
        TEXT value
    }
```

### Описание таблиц

- **clients** — учётные записи клиентов (VPN-пользователей). `email` и `sub_id` — естественные ключи, по которым к клиенту привязываются трафик, устройства и IP.
- **client_traffics** — трафик и активность клиента (up/down, последний вход, последняя выдача подписки). Связан с клиентом по `email` и с инбаундом по `inbound_id`.
- **client_hwids** — устройства клиента (одному клиенту — несколько устройств), связаны по `sub_id`.
- **client_inbounds** — связующая таблица «клиент ↔ инбаунд» (многие ко многим).
- **inbound_client_ips** — последние IP, с которых заходил клиент (по `client_email`).
- **inbounds** — настройки входящих подключений (порт, протокол, `share_addr`, JSON `settings`/`stream_settings`).
- **settings** — хранилище «ключ-значение» настроек панели (порты, пути сертификатов, шаблон xray).

`SETTINGS` — независимая таблица без внешних связей (глобальные настройки панели).

## User stories

Покрывают весь функционал утилиты:

1. **Миграция.** Как администратор 3x-ui, я хочу перенести базу данных и сертификаты на новый сервер с автоматической заменой IP-адресов (v4→v4, v6→v6), чтобы сменить VPS без ручной перенастройки клиентов и инбаундов.
2. **Клиенты.** Как администратор, я хочу видеть по каждому клиенту последнюю активность, список устройств и последний IP, чтобы контролировать использование VPN.
3. **Аудит.** Как администратор, я хочу запускать проверку целостности БД (устройства-сироты, клиенты на выключенных инбаундах, рассинхрон clients↔JSON, дубли портов, битый JSON, просроченные, аномальные счётчики, сироты по внешним ключам, пустые инбаунды), чтобы находить проблемы конфигурации.
4. **Сравнение БД.** Как администратор, я хочу сравнивать две базы данных и видеть различия (клиенты, инбаунды, настройки, таблицы, количество строк), чтобы проверять корректность миграции или находить расхождения между серверами.

#!/bin/sh
# Chạy một lần (service register-cdc): đăng ký connector Postgres -> Kafka, idempotent (PUT config).
set -eu
CONNECT_URL="${CONNECT_URL:-http://connect:8083}"

until curl -fsS "$CONNECT_URL/connectors" >/dev/null; do echo "chờ connect..."; sleep 3; done

curl -fsS -X PUT -H 'Content-Type: application/json' "$CONNECT_URL/connectors/vin-day28-pg/config" -d @- <<JSON
{
  "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
  "plugin.name": "pgoutput",
  "database.hostname": "postgres",
  "database.port": "5432",
  "database.user": "cdc",
  "database.password": "${CDC_PASSWORD}",
  "database.dbname": "capstone",
  "topic.prefix": "vin",
  "publication.name": "day28_publication",
  "publication.autocreate.mode": "disabled",
  "slot.name": "day28_slot",
  "table.include.list": "crm.accounts,erp.orders,erp.credit_requests",
  "snapshot.mode": "initial",
  "tombstones.on.delete": "true",
  "key.converter": "org.apache.kafka.connect.json.JsonConverter",
  "key.converter.schemas.enable": "false",
  "value.converter": "org.apache.kafka.connect.json.JsonConverter",
  "value.converter.schemas.enable": "false"
}
JSON
echo
curl -fsS "$CONNECT_URL/connectors/vin-day28-pg/status"

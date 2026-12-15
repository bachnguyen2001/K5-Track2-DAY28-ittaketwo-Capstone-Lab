#!/bin/bash
# Chỉ chạy khi volume rỗng. Đổi schema = migration hoặc xóa volume (TROUBLESHOOTING).
# Mật khẩu lấy từ biến môi trường, không ghi vào file.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<-SQL
  CREATE ROLE cdc         WITH LOGIN REPLICATION PASSWORD '${CDC_PASSWORD}';
  CREATE ROLE ingest      WITH LOGIN PASSWORD '${INGEST_DB_PASSWORD}';
  CREATE ROLE agent_app   WITH LOGIN PASSWORD '${APP_DB_PASSWORD}';
  CREATE ROLE airflow     WITH LOGIN PASSWORD '${AIRFLOW_DB_PASSWORD}';
  CREATE ROLE litellm     WITH LOGIN PASSWORD '${LITELLM_DB_PASSWORD}';
  CREATE ROLE langfuse    WITH LOGIN PASSWORD '${LANGFUSE_DB_PASSWORD}';
  CREATE ROLE agent_state WITH LOGIN PASSWORD '${AGENT_DB_PASSWORD}';

  CREATE DATABASE capstone;
  CREATE DATABASE airflow  OWNER airflow;
  CREATE DATABASE litellm  OWNER litellm;
  CREATE DATABASE langfuse OWNER langfuse;
  CREATE DATABASE agent    OWNER agent_state;
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname capstone -f /docker-entrypoint-initdb.d/sql/10-schema.sql

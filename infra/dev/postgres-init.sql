-- Dev/test bootstrap. Runs once, on first start of an empty data volume.
-- `creatoros` (superuser) owns the schema and runs migrations.
-- `creatoros_app` is what the API and workers connect as: not a superuser, so row-level security applies.
CREATE ROLE creatoros_app LOGIN PASSWORD 'dev-app-password';
CREATE DATABASE creatoros_test OWNER creatoros;
\connect creatoros
CREATE EXTENSION IF NOT EXISTS vector;
GRANT CONNECT ON DATABASE creatoros TO creatoros_app;
\connect creatoros_test
CREATE EXTENSION IF NOT EXISTS vector;
GRANT CONNECT ON DATABASE creatoros_test TO creatoros_app;

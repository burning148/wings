-- 初始化物理隔离的 wings_demo 与 wings_eval 数据库，
-- 启用 pg_trgm 扩展，并将 langgraph 检查点 Schema
-- 与 Alembic 管理的 public Schema 隔离。

\connect wings_demo
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS langgraph;

SELECT 'CREATE DATABASE wings_eval OWNER wings'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'wings_eval')\gexec

\connect wings_eval
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS langgraph;

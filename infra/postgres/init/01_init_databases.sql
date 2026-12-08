-- Initialize physically isolated wings_demo and wings_eval databases,
-- enable pg_trgm extension, and isolate the langgraph checkpoint schema
-- from Alembic-managed public schema.

\connect wings_demo
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS langgraph;

SELECT 'CREATE DATABASE wings_eval OWNER wings'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'wings_eval')\gexec

\connect wings_eval
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS langgraph;

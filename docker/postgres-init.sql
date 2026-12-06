-- Runs once, the first time the PostgreSQL container starts with an empty volume.
-- Main app tables live in the default "postgres" database (created by app.py).
-- mem0 (persistent user memory) uses a separate database with pgvector.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE DATABASE mem0_db;
\connect mem0_db
CREATE EXTENSION IF NOT EXISTS vector;

-- Runs once, when the Postgres container initialises an empty data directory.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Separate database for the test suite: <main database>_test.
SELECT current_database() || '_test' AS test_db \gset
SELECT format('CREATE DATABASE %I OWNER %I', :'test_db', current_user)
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'test_db')\gexec
\connect :test_db
CREATE EXTENSION IF NOT EXISTS pg_trgm;

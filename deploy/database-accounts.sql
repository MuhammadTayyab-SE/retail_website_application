-- Two limited accounts for the live store, so that the website never uses the postgres account.
--   retail_owner  owns the tables. Use it only to run "manage.py migrate".
--   retail_app    the website. It can read and change the store's data, nothing else.
--
-- Run once as the postgres administrator, connected to the live store's own database:
--   psql -h HOST -U postgres -d YOUR_DATABASE -f deploy/database-accounts.sql
--   then set both passwords with: \password retail_owner   and   \password retail_app
-- It is safe to run again, for example after restoring a backup.
\set ON_ERROR_STOP on
BEGIN;

SELECT 'CREATE ROLE retail_owner LOGIN' WHERE NOT EXISTS
  (SELECT FROM pg_roles WHERE rolname = 'retail_owner') \gexec
SELECT 'CREATE ROLE retail_app LOGIN' WHERE NOT EXISTS
  (SELECT FROM pg_roles WHERE rolname = 'retail_app') \gexec
ALTER ROLE retail_owner NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE retail_app NOSUPERUSER NOCREATEDB NOCREATEROLE;

-- Only these two accounts may connect to this database.
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO retail_owner, retail_app', current_database()) \gexec

-- Hand every table, sequence and function to the owner account.
ALTER SCHEMA public OWNER TO retail_owner;
SELECT format('ALTER TABLE public.%I OWNER TO retail_owner', tablename)
  FROM pg_tables WHERE schemaname = 'public' \gexec
SELECT format('ALTER SEQUENCE public.%I OWNER TO retail_owner', c.relname)
  FROM pg_class c WHERE c.relkind = 'S' AND c.relnamespace = 'public'::regnamespace
  AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.objid = c.oid AND d.deptype IN ('a', 'i')) \gexec
SELECT format('ALTER FUNCTION %s OWNER TO retail_owner', p.oid::regprocedure)
  FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace
  AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') \gexec

-- The website changes data but not tables. New tables get the same rights by themselves.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO retail_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO retail_app;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO retail_app;
ALTER DEFAULT PRIVILEGES FOR ROLE retail_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO retail_app;
ALTER DEFAULT PRIVILEGES FOR ROLE retail_owner IN SCHEMA public
  GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO retail_app;

-- The activity log and applied migrations cannot be rewritten, even with the website's password.
REVOKE UPDATE, DELETE ON access_auditevent FROM retail_app;
REVOKE INSERT, UPDATE, DELETE ON django_migrations FROM retail_app;

COMMIT;

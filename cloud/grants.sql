-- applyer_ingest runs the refresh and cannot see personal data.
-- applyer_app is the user's own machine. Safe to re-run.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA sourcing TO applyer_ingest, applyer_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA sourcing TO applyer_ingest, applyer_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA sourcing TO applyer_ingest, applyer_app;
GRANT USAGE ON SCHEMA applying TO applyer_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA applying TO applyer_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA sourcing GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO applyer_ingest, applyer_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA applying GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO applyer_app;

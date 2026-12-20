Versioned SQL migrations. File name: `NNNN_slug.sql` (4 digits, gap-free, never edit an applied file).
Run: `python studio/server/migrate.py --check` (offline lint), `--status`, `--apply` (needs DATABASE_URL + psycopg).
Each file runs in one transaction; applied versions + sha256 are stored in `schema_migrations`.
Other workstreams: add your tables as new numbered files here, do not edit 0001.

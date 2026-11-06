---
name: Sajilo database
description: Sajilo persists in Replit PostgreSQL, not SQLite; how schema/seed/tests work
---
Sajilo uses Replit's managed PostgreSQL (DATABASE_URL) via a sqlite-style wrapper in server/database.py.
Schema is server/schema.sql, applied to the DEV db by hand (psql); Publish carries it to prod. No startup DDL (only data seeding).
**Why:** autoscale filesystem is ephemeral, SQLite data was at risk; platform rules forbid startup/deploy DDL.
**How to apply:** schema changes -> edit schema.sql, apply to dev, tell user to re-publish. Tests isolate via SAJILO_DB_SCHEMA temp schemas.

CREATE SCHEMA IF NOT EXISTS webgis;
CREATE TABLE IF NOT EXISTS webgis.migration_probe (
  id integer PRIMARY KEY,
  note text
);

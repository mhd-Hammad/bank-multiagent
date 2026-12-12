#!/bin/bash
# this runs once when the postgres volume is first created
# it makes the user and the two databases fineract needs
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<EOSQL
  CREATE ROLE $FINERACT_DB_USER LOGIN PASSWORD '$FINERACT_DB_PASS';
  CREATE DATABASE fineract_tenants OWNER $FINERACT_DB_USER;
  CREATE DATABASE fineract_default OWNER $FINERACT_DB_USER;
EOSQL

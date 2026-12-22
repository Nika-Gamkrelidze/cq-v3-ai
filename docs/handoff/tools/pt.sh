#!/bin/bash
# pt.sh <database number> <pytest args...>: the given tests in a container, on a database of their own
export MSYS_NO_PATHCONV=1
N=$1; shift
W=$(cygpath -w /c/Users/NIKA/Development/cq-wt-tts/backend)
DB=cqbf$N
docker exec cqtest-db psql -q -U cq -d postgres -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB" >/dev/null 2>&1
docker exec -i cqtest-db psql -q -U cq -d $DB < "$W/db/schema.sql" >/dev/null 2>&1
docker exec -i cqtest-db psql -q -U cq -d $DB < "$W/db/seed.sql" >/dev/null 2>&1
docker run --rm --network cqtest-net -v "$W\\app:/app/app:ro" -v "$W\\tests:/app/tests:ro" -v "$W\\db:/app/db:ro" -v "$W\\scripts:/app/scripts:ro" -e HEALTH_SAMPLER_ENABLED=false -e DATABASE_URL=postgresql://cq:cq@cqtest-db:5432/$DB -e MEDIA_ROOT=/tmp/media cqv3-api-test timeout 590 python -m pytest -q -p no:cacheprovider "$@"

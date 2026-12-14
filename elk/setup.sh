#!/usr/bin/env bash
# Runs once from docker compose: field mappings for FraudShield indices,
# then the Kibana data views and dashboard. Safe to re-run.
set -euo pipefail

ES=http://elasticsearch:9200
KIBANA=http://kibana:5601

echo "installing index template"
curl -fsS -X PUT "$ES/_index_template/fraudshield" \
  -H 'Content-Type: application/json' \
  --data-binary @/setup/elasticsearch/index-template.json
echo

echo "importing Kibana dashboard"
# Kibana can report healthy a little before its saved-objects API accepts requests
for attempt in $(seq 1 20); do
  if result=$(curl -fsS -X POST "$KIBANA/api/saved_objects/_import?overwrite=true" \
      -H 'kbn-xsrf: true' \
      --form file=@/setup/kibana/dashboard.ndjson); then
    echo "$result"
    grep -q '"success":true' <<<"$result"
    exit
  fi
  echo "Kibana not ready yet (attempt $attempt), retrying in 5s"
  sleep 5
done
exit 1

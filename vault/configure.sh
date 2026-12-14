#!/usr/bin/env bash
# Sets up the secrets engine, the Jenkins policy and the Jenkins AppRole.
# Needs an unsealed Vault and an admin token in VAULT_TOKEN. Safe to re-run.
#
#   ./configure.sh                 configure and print the Jenkins role ID
#   ./configure.sh --new-secret-id also issue a secret ID for Jenkins
set -euo pipefail
cd "$(dirname "$0")"
export VAULT_ADDR="${VAULT_ADDR:-http://127.0.0.1:8200}"

if ! vault secrets list -format=json | jq -e '."secret/"' >/dev/null; then
  vault secrets enable -path=secret -version=2 kv
fi

if ! vault auth list -format=json | jq -e '."approle/"' >/dev/null; then
  vault auth enable approle
fi

vault policy write jenkins policies/jenkins.hcl

# short-lived tokens: a leaked token is useless within minutes
vault write auth/approle/role/jenkins \
  token_policies=jenkins \
  token_ttl=15m \
  token_max_ttl=30m \
  secret_id_ttl=0

echo "Jenkins role ID: $(vault read -field=role_id auth/approle/role/jenkins/role-id)"

if [[ "${1:-}" == "--new-secret-id" ]]; then
  echo "Jenkins secret ID: $(vault write -f -field=secret_id auth/approle/role/jenkins/secret-id)"
fi

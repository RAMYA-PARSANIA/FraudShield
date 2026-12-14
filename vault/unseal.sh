#!/usr/bin/env bash
# Vault starts sealed after every restart; this unseals it with the key saved at init.
set -euo pipefail
export VAULT_ADDR="${VAULT_ADDR:-http://127.0.0.1:8200}"
INIT_FILE="${VAULT_INIT_FILE:-$HOME/.vault-init.json}"

if vault status -format=json | jq -e '.sealed == false' >/dev/null; then
  echo "Vault is already unsealed"
  exit 0
fi
vault operator unseal "$(jq -r '.unseal_keys_b64[0]' "$INIT_FILE")" >/dev/null
echo "Vault unsealed"

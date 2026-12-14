# Vault server configuration, installed as /etc/vault.d/vault.hcl
# Only reachable from this machine: Jenkins and the CLI run on the same host.

ui       = true
api_addr = "http://127.0.0.1:8200"

storage "file" {
  path = "/opt/vault/data"
}

listener "tcp" {
  address     = "127.0.0.1:8200"
  tls_disable = true
}

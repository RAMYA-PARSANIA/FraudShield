# Jenkins may read FraudShield's secrets and nothing else.
path "secret/data/fraudshield/*" {
  capabilities = ["read"]
}

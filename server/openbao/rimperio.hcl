# ==============================================================================
# Datei:        server/openbao/rimperio.hcl
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.21.19.00.00
# Beschreibung: OpenBao des Stacks: Raft im Volume bao_data, HTTP nur im
#               eigenen Netz "vault" (Backend) und auf 127.0.0.1 des Hosts
#               (rimperio-hostd). Kein UI. TLS/mTLS folgt mit der eigenen PKI
#               (Sicherheitsumbau Stufe 4c). Siehe docs/security/openbao.md.
# ==============================================================================
ui            = false
log_level     = "info"
api_addr      = "http://openbao:8200"
cluster_addr  = "http://openbao:8201"

storage "raft" {
  path    = "/openbao/file"
  node_id = "rimperio-1"
}

listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true
}

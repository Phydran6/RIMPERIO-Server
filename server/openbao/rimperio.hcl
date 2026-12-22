# ==============================================================================
# Datei:        server/openbao/rimperio.hcl
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.22.04.00.00
# Beschreibung: OpenBao des Stacks: Raft im Volume bao_data, HTTP nur im
#               eigenen Netz "vault" (Backend) und auf 127.0.0.1 des Hosts
#               (rimperio-hostd). Kein UI. Knoten-ID und Adressen kommen aus
#               der Umgebung (docker-compose.yml: rimperio-1 / openbao, im
#               Cluster je Knoten rimperio-<n> / openbao-<n>, ab 0.57). Siehe
#               docs/security/openbao.md.
# ==============================================================================
ui            = false
log_level     = "info"

# node_id, api_addr, cluster_addr: BAO_RAFT_NODE_ID, BAO_API_ADDR,
# BAO_CLUSTER_ADDR (docker-compose.yml).
storage "raft" {
  path = "/openbao/file"
}

listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true
}

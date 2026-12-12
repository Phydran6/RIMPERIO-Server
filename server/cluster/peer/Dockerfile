# ---------------------------------------------------------------------------
# Datei:        server/cluster/peer/Dockerfile
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.12.14.00.00
# Beschreibung: cluster-peer - der verschluesselte Draht zum Partnerknoten.
#
#   Ein schlanker SSH-Client, sonst nichts. Er haelt einen Tunnel zum Partner
#   offen und stellt im Docker-Netz zwei Ports bereit:
#     cluster-peer:5432    PostgreSQL des Partners (Replikation, Schreibzugriff)
#     cluster-peer:18000   API des Partners (wenn der Partner Leader ist)
#   Laeuft ohne root, ohne Rechte, mit schreibgeschuetztem Dateisystem.
# ---------------------------------------------------------------------------
FROM alpine:3.22

RUN apk add --no-cache openssh-client-default tini \
 && addgroup -S -g 10001 rimperio \
 && adduser -S -D -H -u 10001 -G rimperio -h /tmp -s /sbin/nologin rimperio

COPY link.sh /usr/local/bin/link.sh
RUN chmod 0755 /usr/local/bin/link.sh

USER 10001:10001
ENV HOME=/tmp
ENTRYPOINT ["/sbin/tini", "--", "/usr/local/bin/link.sh"]

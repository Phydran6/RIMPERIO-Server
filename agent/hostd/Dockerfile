# ---------------------------------------------------------------------------
# Datei:        agent/hostd/Dockerfile
# Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
# Autor:        Phydran6
# Version:      2026.12.19.10.00.00
# Beschreibung: Baut rimperio-hostd (nur Go-Standardbibliothek, kein Download)
#               und legt ihn mit dem Installationsskript in ein kleines Image.
#               Daraus holen install.sh und das Wartungsskript das Programm;
#               für ältere Installationen richtet der Dienst hostd-bootstrap
#               es einmalig auf dem Host ein (bootstrap.sh).
#               Build-Kontext: ./agent
# ---------------------------------------------------------------------------
FROM golang:1.26-alpine AS build
WORKDIR /src
COPY go.mod go.sum ./
COPY internal/hostd ./internal/hostd
COPY cmd/rimperio-hostd ./cmd/rimperio-hostd
ARG HOSTD_VERSION=local
RUN CGO_ENABLED=0 GOFLAGS=-mod=mod GOPROXY=off go build -trimpath \
      -ldflags "-s -w -X github.com/Phydran6/RIMPERIO-Server/agent/internal/hostd.Version=${HOSTD_VERSION}" \
      -o /out/rimperio-hostd ./cmd/rimperio-hostd

FROM alpine:3
RUN apk add --no-cache util-linux-misc
COPY --from=build /out/rimperio-hostd /usr/local/lib/rimperio/rimperio-hostd
COPY hostd/install-hostd.sh hostd/bootstrap.sh /usr/local/lib/rimperio/
RUN chmod 0755 /usr/local/lib/rimperio/*
ENTRYPOINT ["/bin/sh", "/usr/local/lib/rimperio/bootstrap.sh"]

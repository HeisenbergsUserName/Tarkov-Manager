#!/bin/bash
# Retry unapplied renewals on later timer runs, including after an interrupted restart.
set -euo pipefail
host="${PUBLIC_HOST:?Set PUBLIC_HOST}"
lineage=/etc/letsencrypt/live/$host
openssl x509 -in "$lineage/fullchain.pem" -checkend 0 -noout
expected=$(openssl x509 -in "$lineage/fullchain.pem" -noout -fingerprint -sha256)
served() {
    timeout 6 openssl s_client -connect 127.0.0.1:443 -verify_ip "$host" -verify_return_error \
        </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
}
if [[ "$(served || true)" != "$expected" ]]; then
    systemctl restart linux-traffic.service
    for attempt in {1..20}; do
        sleep 1
        if [[ "$(served || true)" == "$expected" ]]; then
            exit 0
        fi
    done
    echo "HTTPS certificate activation failed" >&2
    exit 1
fi

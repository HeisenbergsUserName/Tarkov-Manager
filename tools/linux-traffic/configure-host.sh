#!/bin/bash
# Run as root on the destination after issuing the IP certificate.
set -euo pipefail
host=$(python3 -I -c 'import ipaddress,os; print(ipaddress.IPv4Address(os.environ["PUBLIC_HOST"]))')
lineage="/etc/letsencrypt/live/$host"
test -s "$lineage/fullchain.pem"
test -s "$lineage/privkey.pem"
config=/etc/tarkov-manager
dropin=/etc/systemd/system/linux-traffic.service.d
install -d -m 0755 "$config" "$dropin"
printf 'PUBLIC_HOST=%s\n' "$host" > "$config/public.env"
# LoadCredential paths are literal. Only ExecStart arguments use variable expansion.
printf 'LoadCredential=fullchain.pem:%s/fullchain.pem\nLoadCredential=privkey.pem:%s/privkey.pem\n' \
    "$lineage" "$lineage" > "$dropin/tls.conf"
systemctl daemon-reload

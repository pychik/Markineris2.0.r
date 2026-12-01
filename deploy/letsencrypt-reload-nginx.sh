#!/bin/sh
# Install in /etc/letsencrypt/renewal-hooks/deploy/ after initial issuance.
set -eu
[ "${RENEWED_LINEAGE:-}" = /etc/letsencrypt/live/marka-service.ru ] || exit 0
/usr/bin/docker exec nginx nginx -t
/usr/bin/docker exec nginx nginx -s reload

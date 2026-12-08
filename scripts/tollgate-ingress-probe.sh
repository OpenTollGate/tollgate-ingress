#!/bin/sh
# Run the synthetic ingress probe and optionally alert on failure.
#
#   TOLLGATE_PROBE_ENV=/etc/tollgate-ingress/probe.env \
#     /usr/local/sbin/tollgate-ingress-probe.sh
#
# Exit 0 when the probe reports at least one healthy endpoint, 1 otherwise.
set -u

ENV_FILE="${TOLLGATE_PROBE_ENV:-/etc/tollgate-ingress/probe.env}"
if [ -r "$ENV_FILE" ]; then
	. "$ENV_FILE"
fi

: "${TOLLGATE_DB:=/var/lib/tollgate-ingress/ingress.db}"
: "${TOLLGATE_SERVICE:?TOLLGATE_SERVICE is required}"
: "${TOLLGATE_URL:=https://{host}/health}"
BIN="${TOLLGATE_BIN:-tollgate-ingress}"

if "$BIN" --db "$TOLLGATE_DB" synthetic-probe \
	--service "$TOLLGATE_SERVICE" \
	--url-template "$TOLLGATE_URL"; then
	exit 0
fi

if [ -n "${TOLLGATE_ALERT_COMMAND:-}" ]; then
	sh -c "$TOLLGATE_ALERT_COMMAND" || true
fi
exit 1

#!/bin/sh
# node-bond-supervisor.sh — cross-platform multi-WAN MPTCP supervisor.
#
#   node-bond-supervisor.sh tick [--no-proxy]
#   node-bond-supervisor.sh status
#   node-bond-supervisor.sh teardown
#
# It discovers IPv4 uplinks (or uses the explicit list), registers one MPTCP
# endpoint per uplink, adds per-source policy routes so each subflow leaves the
# right adapter, sets the MPTCP limits, and restarts ss-local when the endpoint
# set changes. It never changes the main default route.
#
# Runs on Debian/Ubuntu (dash/sh) and OpenWrt (BusyBox ash).
set -u
set -f

CONF="${NODE_BOND_CONF:-/etc/node-bond/bond.conf}"
[ -r "$CONF" ] && . "$CONF"

STATE_DIR="${STATE_DIR:-/etc/node-bond/state}"
STATE="$STATE_DIR/state"
CAND="$STATE_DIR/candidates"
MANAGED="$STATE_DIR/managed"
LOCK="$STATE_DIR/lock"

MODE="${1:-tick}"
NO_PROXY=0
[ "${2:-}" = "--no-proxy" ] && NO_PROXY=1

log() { logger -t node-bond -- "$*" 2>/dev/null || true; }

backup_for() {
	for pat in $BACKUP_PREFIXES $BACKUP_INTERFACES; do
		case "$1" in $pat) return 0 ;; esac
	done
	return 1
}

excluded() {
	for pat in $EXCLUDE; do
		case "$1" in $pat) return 0 ;; esac
	done
	return 1
}

emit_iface() {
	iface="$1"
	cidr="${2:-}"
	[ -n "$cidr" ] || cidr=$(ip -4 -o addr show dev "$iface" 2>/dev/null | awk '{print $4; exit}')
	[ -n "$cidr" ] || return 0
	addr="${cidr%/*}"
	case "$addr" in
		127.*|169.254.*) return 0 ;;
	esac
	gw=$(ip route show default dev "$iface" 2>/dev/null | awk '/^default/ {print $3; exit}')
	if [ -z "$gw" ]; then
		# A /24 with a working .1 gateway but no DHCP default is still usable.
		case "$cidr" in
			*/24) gw="${addr%.*}.1" ;;
			*) return 0 ;;
		esac
	fi
	ping -I "$iface" -c1 -W2 "$gw" >/dev/null 2>&1 || return 0
	backup=0
	backup_for "$iface" && backup=1
	printf '%s %s %s %s %s\n' "$iface" "$addr" "$gw" "$cidr" "$backup" >> "$CAND.tmp"
}

discover() {
	: > "$CAND.tmp"
	if [ -n "${INTERFACES:-}" ]; then
		for iface in $INTERFACES; do
			emit_iface "$iface"
		done
	else
		ip -4 -o addr show 2>/dev/null | while read -r _idx iface _fam cidr _rest; do
			excluded "$iface" && continue
			emit_iface "$iface" "$cidr"
		done
	fi
	mv "$CAND.tmp" "$CAND"
}

proxy_running() {
	if command -v pgrep >/dev/null 2>&1; then
		pgrep -f 'ss-local.*ss-local.json' >/dev/null 2>&1 ||
			pgrep -f 'ss-redir.*ss-local.json' >/dev/null 2>&1
	else
		ps 2>/dev/null | grep -v grep | grep -q 'ss-local.*ss-local.json' ||
			ps 2>/dev/null | grep -v grep | grep -q 'ss-redir.*ss-local.json'
	fi
}

tproxy_running() {
	nft list table inet node_bond >/dev/null 2>&1
}

ensure_tproxy() {
	[ "${BOND_MODE:-socks}" = "tproxy" ] || return 0
	if [ -z "${TPROXY_NFT:-}" ] || [ ! -f "$TPROXY_NFT" ]; then
		log "tproxy nft file is missing: ${TPROXY_NFT:-unset}"
		return 1
	fi
	if ! tproxy_running; then
		nft -f "$TPROXY_NFT" 2>/dev/null || {
			log "failed to load $TPROXY_NFT"
			return 1
		}
	fi
	ip rule del fwmark "$TPROXY_MARK" lookup "$TPROXY_TABLE" 2>/dev/null || true
	ip rule add fwmark "$TPROXY_MARK" lookup "$TPROXY_TABLE" pref 100 2>/dev/null || true
	ip route replace local 0.0.0.0/0 dev lo table "$TPROXY_TABLE" 2>/dev/null || true
}

ensure_proxy() {
	proxy_running && return 0
	[ -n "${SERVICE_RESTART:-}" ] || return 0
	sh -c "$SERVICE_RESTART" >/dev/null 2>&1 || true
	log "restarted the proxy via: $SERVICE_RESTART"
}

write_state() {
	{
		printf 'ts=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
		printf 'candidates=%s\n' "$(wc -l < "$CAND" 2>/dev/null | tr -d ' ')"
		printf 'endpoints=%s\n' "$(ip mptcp endpoint show 2>/dev/null | wc -l | tr -d ' ')"
		printf 'proxy=%s\n' "$(proxy_running && echo up || echo down)"
		printf 'mode=%s\n' "${BOND_MODE:-socks}"
		printf 'tproxy=%s\n' "$(tproxy_running && echo up || echo down)"
		printf 'limits=%s\n' "$(ip mptcp limits show 2>/dev/null | tr '\n' ' ')"
	} > "$STATE.tmp" && mv "$STATE.tmp" "$STATE"
}

print_status() {
	echo "candidates: iface address gateway cidr backup"
	cat "$CAND" 2>/dev/null || true
	echo "managed: address iface table pref"
	cat "$MANAGED" 2>/dev/null || true
	echo "endpoints:"
	ip mptcp endpoint show 2>/dev/null || true
	echo "limits: $(ip mptcp limits show 2>/dev/null | tr '\n' ' ')"
	echo "proxy: $(proxy_running && echo up || echo down)"
	echo "mode: ${BOND_MODE:-socks}"
	if [ "${BOND_MODE:-socks}" = "tproxy" ]; then
		echo "tproxy: $(tproxy_running && echo up || echo down)"
	fi
	cat "$STATE" 2>/dev/null || true
}

tick() {
	mkdir -p "$STATE_DIR" 2>/dev/null || true
	if ! mkdir "$LOCK" 2>/dev/null; then
		log "another tick is running; skipping"
		return 0
	fi
	trap 'rmdir "$LOCK" 2>/dev/null' EXIT INT TERM

	if ! ip mptcp limits show >/dev/null 2>&1; then
		log "ip mptcp is unavailable; install ip-full/iproute2"
		return 1
	fi

	discover
	old=""
	[ -r "$MANAGED" ] && old=$(cat "$MANAGED")
	new=""
	i=0
	while read -r iface addr gw cidr backup; do
		[ -n "$iface" ] || continue
		i=$((i + 1))
		table=$((TABLE_BASE + i))
		pref=$((PREF_BASE + i))

		# Per-source policy routing: the subflow from this address must leave
		# through this adapter, not the main default.
		ip route replace default via "$gw" dev "$iface" table "$table" 2>/dev/null || true
		ip route replace "$cidr" dev "$iface" src "$addr" table "$table" 2>/dev/null || true
		# Delete only this source/table pair, never unrelated rules.
		ip rule del from "$addr"/32 lookup "$table" 2>/dev/null || true
		ip rule add from "$addr"/32 lookup "$table" pref "$pref" 2>/dev/null || true

		if ! ip mptcp endpoint show 2>/dev/null | awk -v a="$addr" '$1 == a { found=1 } END { exit !found }'; then
			if [ "$backup" = "1" ]; then
				ip mptcp endpoint add "$addr" dev "$iface" subflow backup 2>/dev/null || true
			else
				ip mptcp endpoint add "$addr" dev "$iface" subflow 2>/dev/null || true
			fi
		fi
		new="$new$addr $iface $table $pref
"
	done < "$CAND"

	ip mptcp limits set subflow "${SUBFLOWS:-8}" add_addr_accepted "${ADD_ADDR_ACCEPTED:-8}" 2>/dev/null || true
	printf '%s' "$new" > "$MANAGED.tmp" && mv "$MANAGED.tmp" "$MANAGED"

	# Remove endpoints/rules for adapters that disappeared.
	printf '%s' "$old" | while read -r addr iface table pref; do
		[ -n "$addr" ] || continue
		printf '%s' "$new" | grep -q "^$addr " && continue
		id=$(ip mptcp endpoint show 2>/dev/null | awk -v a="$addr" '$1 == a { print $3; exit }')
		[ -n "$id" ] && ip mptcp endpoint delete id "$id" 2>/dev/null || true
		ip rule del from "$addr"/32 lookup "$table" 2>/dev/null || true
		ip route flush table "$table" 2>/dev/null || true
		log "removed stale endpoint $addr on $iface"
	done

	# tproxy rules must exist before the service starts; --no-proxy only skips
	# the proxy restart.
	ensure_tproxy
	[ "$NO_PROXY" = "1" ] || ensure_proxy
	write_state
	print_status
}

teardown() {
	if [ "${BOND_MODE:-socks}" = "tproxy" ]; then
		nft delete table inet node_bond 2>/dev/null || true
		ip rule del fwmark "$TPROXY_MARK" lookup "$TPROXY_TABLE" 2>/dev/null || true
		ip route flush table "$TPROXY_TABLE" 2>/dev/null || true
		[ -n "${TPROXY_NFT:-}" ] && rm -f "$TPROXY_NFT"
	fi
	if [ -r "$MANAGED" ]; then
		while read -r addr iface table pref; do
			[ -n "$addr" ] || continue
			id=$(ip mptcp endpoint show 2>/dev/null | awk -v a="$addr" '$1 == a { print $3; exit }')
			[ -n "$id" ] && ip mptcp endpoint delete id "$id" 2>/dev/null || true
			ip rule del from "$addr"/32 lookup "$table" 2>/dev/null || true
			ip route flush table "$table" 2>/dev/null || true
		done < "$MANAGED"
	fi
	rm -f "$MANAGED" "$CAND" "$STATE"
	rmdir "$LOCK" 2>/dev/null || true
	log "torn down"
}

case "$MODE" in
	tick) tick ;;
	status) print_status ;;
	teardown) teardown ;;
	*)
		echo "usage: $0 tick [--no-proxy] | status | teardown" >&2
		exit 1
		;;
esac

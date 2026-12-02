#!/usr/bin/env bash
# macOS: enable IPv6 forwarding, add a route to the Thread network via the hub,
# run ra.py, and roll everything back on exit.
#
# Usage:
#   cp config.example.env config.env   # then edit the values
#   sudo ./start.sh
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
CONFIG="${1:-$DIR/config.env}"

if [[ "$(uname)" != "Darwin" ]]; then
  echo "This script is for macOS (uses route/sysctl syntax of BSD)." >&2
  exit 1
fi
if [[ $EUID -ne 0 ]]; then
  echo "Needs root: sudo ./start.sh" >&2
  exit 1
fi
if [[ ! -f "$CONFIG" ]]; then
  echo "$CONFIG not found. Copy config.example.env to config.env and fill it in." >&2
  exit 1
fi
# shellcheck disable=SC1090
source "$CONFIG"

: "${IFACE:?IFACE is not set}"
: "${LAN_PREFIX:?LAN_PREFIX is not set}"
: "${THREAD_PREFIX:?THREAD_PREFIX is not set}"
: "${HUB_LL:?HUB_LL is not set (hub link-local address, fe80::...)}"

THREAD_NET="${THREAD_PREFIX%/*}"
THREAD_LEN="${THREAD_PREFIX#*/}"
OLD_FWD="$(sysctl -n net.inet6.ip6.forwarding)"

cleanup() {
  echo
  echo "Rolling back: ip6.forwarding -> $OLD_FWD, removing route"
  sysctl -w net.inet6.ip6.forwarding="$OLD_FWD" >/dev/null || true
  route delete -inet6 "$THREAD_NET" -prefixlen "$THREAD_LEN" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

sysctl -w net.inet6.ip6.forwarding=1 >/dev/null
# drop a stale route left over from an unclean exit
route delete -inet6 "$THREAD_NET" -prefixlen "$THREAD_LEN" >/dev/null 2>&1 || true
route add -inet6 "$THREAD_NET" -prefixlen "$THREAD_LEN" "${HUB_LL}%${IFACE}"

# keep the Mac awake while commissioning
caffeinate -d -w $$ &

python3 "$DIR/ra.py" --iface "$IFACE" --prefix "$LAN_PREFIX" --thread "$THREAD_PREFIX"

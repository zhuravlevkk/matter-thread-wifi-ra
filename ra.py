#!/usr/bin/env python3
"""Temporary IPv6 Router Advertisement (RA) emulator for macOS.

Why: some ISP modems/routers do not deliver the RAs sent by a Thread border
router (e.g. IKEA DIRIGERA) to Wi-Fi clients. The phone then has no IPv6 route
to the Thread network and Matter-over-Thread commissioning fails at the last
step ("Pairing failed").

This script sends, over Wi-Fi, the same two things the hub sends over Ethernet:
  * Prefix Information option - so clients get an address in the hub's ULA /64;
  * Route Information option  - a route to the Thread /64 via this Mac.

Run it through start.sh (it enables IPv6 forwarding, adds the route to the hub
and rolls everything back on exit). Needs root.
"""
import argparse
import ipaddress
import re
import socket
import struct
import subprocess
import sys
import time


def net64(cidr: str) -> bytes:
    net = ipaddress.IPv6Network(cidr, strict=True)
    if net.prefixlen != 64:
        sys.exit(f"{cidr}: a /64 prefix is required")
    return net.network_address.packed[:8]


def build_ra(mac: bytes, lan_prefix: bytes, thread_prefix: bytes, lifetime: int) -> bytes:
    # RA header: type=134, code=0, checksum=0 (the kernel fills it in),
    # cur hop limit=64, flags=0, router lifetime, reachable=0, retrans=0.
    # NOTE: router lifetime must be > 0, otherwise iOS ignores the RA.
    header = struct.pack("!BBHBBHII", 134, 0, 0, 64, 0, lifetime, 0, 0)
    # Source link-layer address option
    sll = struct.pack("!BB", 1, 1) + mac
    # Prefix Information option: /64, flags on-link + autonomous (SLAAC)
    pio = struct.pack("!BBBBIII", 3, 4, 64, 0xC0, lifetime, lifetime, 0) + lan_prefix + b"\x00" * 8
    # Route Information option: /64, preference medium
    rio = struct.pack("!BBBBI", 24, 2, 64, 0x00, lifetime) + thread_prefix
    return header + sll + pio + rio


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--iface", default="en0", help="Wi-Fi interface of the Mac (default: en0)")
    p.add_argument("--prefix", required=True, help="LAN ULA /64 the hub uses, e.g. fd00:1111:2222:3333::/64")
    p.add_argument("--thread", required=True, help="Thread /64, e.g. fd00:aaaa:bbbb:1::/64")
    p.add_argument("--lifetime", type=int, default=1800, help="lifetime in seconds (default: 1800)")
    p.add_argument("--interval", type=int, default=5, help="send interval in seconds (default: 5)")
    a = p.parse_args()

    out = subprocess.check_output(["ifconfig", a.iface]).decode()
    m = re.search(r"ether ([0-9a-f:]{17})", out)
    if not m:
        sys.exit(f"could not find the MAC address of {a.iface}")
    mac = bytes.fromhex(m.group(1).replace(":", ""))

    ra = build_ra(mac, net64(a.prefix), net64(a.thread), a.lifetime)

    s = socket.socket(socket.AF_INET6, socket.SOCK_RAW, socket.IPPROTO_ICMPV6)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 255)  # RAs must have hop limit 255
    idx = socket.if_nametoindex(a.iface)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, idx)

    print(f"Sending RA every {a.interval}s on {a.iface} (prefix {a.prefix}, thread {a.thread}). Ctrl+C to stop.")
    while True:
        s.sendto(ra, ("ff02::1", 0, 0, idx))
        time.sleep(a.interval)


if __name__ == "__main__":
    main()

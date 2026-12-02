#!/usr/bin/env python3
"""Temporary IPv6 Router Advertisement (RA) helper for macOS: fixes Matter-over-Thread
"Pairing failed" when the router's Wi-Fi does not deliver the Thread border router's
RAs to the phone.

Run it, nothing to configure:

    sudo python3 thread_ra.py

It finds the border router (e.g. IKEA DIRIGERA) via mDNS, reads its LAN prefix,
link-local address and the Thread (OMR) prefix from the hub itself, then:
  * enables IPv6 forwarding on this Mac,
  * adds a route to the Thread prefix via the hub,
  * sends RAs on Wi-Fi (Prefix Information + Route Information) every few seconds,
and rolls everything back when you press Ctrl+C.

Use --dry-run to only discover and print the parameters (no root, no changes).
Python 3 standard library only.
"""
import argparse
import ipaddress
import os
import random
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import time

MDNS_V4 = ("224.0.0.251", 5353)
MDNS_V6 = "ff02::fb"
T_A, T_PTR, T_TXT, T_AAAA, T_SRV = 1, 12, 16, 28, 33
MESHCOP = "_meshcop._udp.local"


# ---------------------------------------------------------------- minimal DNS/mDNS
def enc_name(name: str) -> bytes:
    out = b""
    for label in name.rstrip(".").split("."):
        raw = label.encode()
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def build_query(questions) -> bytes:
    pkt = struct.pack("!HHHHHH", 0, 0, len(questions), 0, 0, 0)
    for name, qtype in questions:
        pkt += enc_name(name) + struct.pack("!HH", qtype, 1)
    return pkt


def read_name(buf: bytes, off: int):
    labels, jumped, end, hops = [], False, off, 0
    while True:
        n = buf[off]
        if n == 0:
            off += 1
            break
        if n & 0xC0 == 0xC0:
            ptr = ((n & 0x3F) << 8) | buf[off + 1]
            if not jumped:
                end = off + 2
            jumped = True
            off = ptr
            hops += 1
            if hops > 64:
                raise ValueError("compression loop")
            continue
        labels.append(buf[off + 1:off + 1 + n].decode("utf-8", "replace"))
        off += 1 + n
    if not jumped:
        end = off
    return ".".join(labels), end


def parse_packet(buf: bytes):
    """Yield (name, rtype, value) for PTR/SRV/TXT/AAAA records of a DNS message."""
    qd, an, ns, ar = struct.unpack("!HHHH", buf[4:12])
    off = 12
    for _ in range(qd):
        _, off = read_name(buf, off)
        off += 4
    for _ in range(an + ns + ar):
        name, off = read_name(buf, off)
        rtype, _cls, _ttl, rdlen = struct.unpack("!HHIH", buf[off:off + 10])
        off += 10
        rd = off
        off += rdlen
        if rtype == T_PTR:
            yield name, rtype, read_name(buf, rd)[0]
        elif rtype == T_SRV:
            port = struct.unpack("!H", buf[rd + 4:rd + 6])[0]
            yield name, rtype, (read_name(buf, rd + 6)[0], port)
        elif rtype == T_TXT:
            kv, p = {}, rd
            while p < rd + rdlen:
                ln = buf[p]
                item = buf[p + 1:p + 1 + ln]
                p += 1 + ln
                if b"=" in item:
                    k, v = item.split(b"=", 1)
                    kv[k.decode("ascii", "replace").lower()] = v
            yield name, rtype, kv
        elif rtype == T_AAAA and rdlen == 16:
            yield name, rtype, ipaddress.IPv6Address(buf[rd:rd + 16])


class Store:
    def __init__(self):
        self.ptr, self.srv, self.txt, self.aaaa = set(), {}, {}, {}

    def add(self, buf: bytes):
        try:
            for name, rtype, val in parse_packet(buf):
                k = name.lower()
                if rtype == T_PTR and k == MESHCOP:
                    self.ptr.add(val)
                elif rtype == T_SRV:
                    self.srv[k] = val
                elif rtype == T_TXT:
                    self.txt.setdefault(k, {}).update(val)
                elif rtype == T_AAAA:
                    self.aaaa.setdefault(k, set()).add(val)
        except (ValueError, IndexError, struct.error):
            pass  # ignore malformed packets from other devices


class Asker:
    """Sends mDNS questions (legacy unicast style) and collects the answers."""

    def __init__(self, iface=None, ip4=None, targets=None):
        self.socks, self.targets = [], targets
        if targets is None:
            s4 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s4.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            if ip4:
                s4.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip4))
            s6 = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
            s6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 255)
            idx = socket.if_nametoindex(iface) if iface else 0
            if idx:
                s6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, idx)
            self.socks = [s4, s6]
            self.targets = [(s4, MDNS_V4), (s6, (MDNS_V6, 5353, 0, idx))]
        else:  # tests
            self.socks = [t[0] for t in targets]

    def ask(self, store: Store, questions, wait=2.5):
        pkt = build_query(questions)
        end = time.time() + wait
        sends = [0.0, 0.7, 1.6]
        start = time.time()
        while True:
            now = time.time()
            while sends and now - start >= sends[0]:
                sends.pop(0)
                for s, addr in self.targets:
                    try:
                        s.sendto(pkt, addr)
                    except OSError:
                        pass
            if now >= end:
                return
            r, _, _ = select.select(self.socks, [], [], min(0.2, end - now))
            for s in r:
                try:
                    data, _ = s.recvfrom(9000)
                except OSError:
                    continue
                store.add(data)


def discover(asker: Asker, wait=2.5):
    """Return a list of Thread border routers: dicts with name, host, txt, addrs."""
    st = Store()
    asker.ask(st, [(MESHCOP, T_PTR)], wait + 0.5)
    for inst in sorted(st.ptr):
        if inst.lower() not in st.srv or inst.lower() not in st.txt:
            asker.ask(st, [(inst, T_SRV), (inst, T_TXT)], wait)
    hubs = []
    for inst in sorted(st.ptr):
        k = inst.lower()
        if k not in st.srv:
            continue
        host = st.srv[k][0]
        if host.lower() not in st.aaaa:
            asker.ask(st, [(host, T_AAAA)], wait)
        hubs.append({
            "name": inst.split("._meshcop")[0].replace("\\032", " "),
            "host": host,
            "txt": st.txt.get(k, {}),
            "addrs": sorted(st.aaaa.get(host.lower(), set()), key=str),
        })
    return hubs


# ---------------------------------------------------------------- derive parameters
def derive(hub):
    """Return (lan /64, thread /64, hub link-local) found for this hub; items may be None."""
    ll = [a for a in hub["addrs"] if a.is_link_local]  # a hub can have several; see pick_ll()
    thread = None
    omr = hub["txt"].get("omr")
    if omr and len(omr) == 9 and omr[0] == 64:
        thread = ipaddress.IPv6Network((omr[1:9] + b"\x00" * 8, 64))
    cands = [a for a in hub["addrs"] if not a.is_link_local and not a.is_multicast and not a.is_loopback
             and not (thread and a in thread)]
    cands.sort(key=lambda a: 0 if a.is_private else 1)  # prefer ULA
    lan = ipaddress.IPv6Network((int(cands[0]) >> 64 << 64, 64)) if cands else None
    return lan, thread, ll


# ---------------------------------------------------------------- macOS helpers
def sh(*cmd, check=False):
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def default_iface():
    m = re.search(r"interface:\s*(\S+)", sh("route", "-n", "get", "default").stdout)
    return m.group(1) if m else "en0"


def is_wifi(iface):
    out = sh("networksetup", "-listallhardwareports").stdout
    m = re.search(r"Hardware Port: (.*)\nDevice: " + re.escape(iface) + r"\b", out)
    return (m.group(1).strip() == "Wi-Fi") if m else None


def ll_alive(addr, iface):
    try:
        r = subprocess.run(["ping6", "-c", "2", "-n", f"{addr}%{iface}"], capture_output=True, timeout=6)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0


def pick_ll(cands, iface, fallback=True):
    """A hub may advertise several link-local addresses and not all of them answer
    (stale/privacy addresses). Return the first one that replies to a ping."""
    for a in cands:
        if ll_alive(a, iface):
            return a
    if cands and fallback:
        print("! none of the hub's link-local addresses answered ping; using the first one anyway")
        return cands[0]
    return None


def build_ra(mac: bytes, lan: bytes, thread: bytes, lifetime: int) -> bytes:
    # type=134 code=0 checksum=0 (kernel fills it) hop limit=64 flags=0 router lifetime
    # (must be > 0, iOS ignores RAs with 0), reachable=0, retrans=0
    header = struct.pack("!BBHBBHII", 134, 0, 0, 64, 0, lifetime, 0, 0)
    sll = struct.pack("!BB", 1, 1) + mac
    pio = struct.pack("!BBBBIII", 3, 4, 64, 0xC0, lifetime, lifetime, 0) + lan + b"\x00" * 8  # on-link + SLAAC
    rio = struct.pack("!BBBBI", 24, 2, 64, 0x00, lifetime) + thread  # route to Thread /64
    return header + sll + pio + rio


def build_ra_withdraw(mac: bytes, thread: bytes) -> bytes:
    """Final RA sent on exit: router lifetime 0 (this Mac is no longer a default router) and a
    Route Information option with lifetime 0 (drop the route to the Thread /64). The LAN prefix is
    deliberately left out: it belongs to the hub's network, we only ever echoed it."""
    header = struct.pack("!BBHBBHII", 134, 0, 0, 64, 0, 0, 0, 0)
    sll = struct.pack("!BB", 1, 1) + mac
    rio = struct.pack("!BBBBI", 24, 2, 64, 0x00, 0) + thread
    return header + sll + rio


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="only discover and print, change nothing")
    ap.add_argument("--iface", help="Wi-Fi interface of this Mac (default: the default-route interface)")
    ap.add_argument("--hub", help="pick the border router whose name/host contains this text")
    ap.add_argument("--prefix", help="override: LAN ULA /64 the hub uses")
    ap.add_argument("--thread", help="override: Thread /64")
    ap.add_argument("--hub-ll", help="override: hub link-local address")
    ap.add_argument("--lifetime", type=int, default=1800)
    ap.add_argument("--interval", type=int, default=5)
    a = ap.parse_args()

    if sys.platform != "darwin":
        sys.exit("This tool is for macOS (it uses BSD route/sysctl).")
    if not a.dry_run and os.geteuid() != 0:
        sys.exit("Needs root: sudo python3 thread_ra.py   (or use --dry-run)")

    iface = a.iface or default_iface()
    if is_wifi(iface) is False:
        print(f"! {iface} is not a Wi-Fi interface. The phone must be reachable through the interface "
              f"this Mac sends RAs on; use --iface if needed.")
    ip4 = sh("ipconfig", "getifaddr", iface).stdout.strip() or None
    print(f"Interface: {iface}")

    print("Looking for a Thread border router via mDNS ...")
    hubs = discover(Asker(iface, ip4))
    if a.hub:
        hubs = [h for h in hubs if a.hub.lower() in (h["name"] + h["host"]).lower()]
    if not hubs:
        sys.exit("No border router found. Is this Mac on the same Wi-Fi as the hub? macOS may also have "
                 "asked to allow incoming connections for Python - allow it and retry. "
                 "Otherwise pass --prefix, --thread and --hub-ll by hand (see README).")
    if len(hubs) > 1:
        print("Several border routers found, pick one with --hub <text>:")
        for h in hubs:
            print(f"  {h['name']}  ({h['host']})")
        sys.exit(1)
    hub = hubs[0]
    lan, thread, ll_all = derive(hub)
    ll = pick_ll(ll_all, iface) if not a.hub_ll else None
    if a.prefix:
        lan = ipaddress.IPv6Network(a.prefix, strict=False)
    if a.thread:
        thread = ipaddress.IPv6Network(a.thread, strict=False)
    if a.hub_ll:
        ll = ipaddress.IPv6Address(a.hub_ll.split("%")[0])
    print(f"Hub:            {hub['name']} ({hub['host']})")
    print(f"LAN prefix:     {lan}")
    print(f"Thread prefix:  {thread}")
    print(f"Hub link-local: {ll}")
    missing = [n for n, v in (("LAN prefix (--prefix)", lan), ("Thread prefix (--thread)", thread),
                               ("hub link-local (--hub-ll)", ll)) if v is None]
    if missing:
        sys.exit("Could not determine: " + ", ".join(missing))
    if lan.prefixlen != 64 or thread.prefixlen != 64:
        sys.exit("Prefixes must be /64")
    if a.dry_run:
        print("Dry run: nothing changed.")
        return

    m = re.search(r"ether ([0-9a-f:]{17})", sh("ifconfig", iface).stdout)
    if not m:
        sys.exit(f"Could not read the MAC address of {iface}")
    mac = bytes.fromhex(m.group(1).replace(":", ""))
    ra = build_ra(mac, lan.network_address.packed[:8], thread.network_address.packed[:8], a.lifetime)
    ra_bye = build_ra_withdraw(mac, thread.network_address.packed[:8])

    tnet = str(thread.network_address)
    old_fwd = sh("sysctl", "-n", "net.inet6.ip6.forwarding").stdout.strip() or "0"
    caff = None
    s = None
    idx = None
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(0))
    try:
        sh("sysctl", "-w", "net.inet6.ip6.forwarding=1", check=True)
        sh("route", "delete", "-inet6", tnet, "-prefixlen", "64")  # stale route, if any
        r = sh("route", "add", "-inet6", tnet, "-prefixlen", "64", f"{ll}%{iface}")
        if r.returncode != 0:
            sys.exit("route add failed: " + (r.stderr or r.stdout).strip())
        caff = subprocess.Popen(["caffeinate", "-d", "-i"])  # keep the Mac awake
        s = socket.socket(socket.AF_INET6, socket.SOCK_RAW, socket.IPPROTO_ICMPV6)
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 255)  # RAs need hop limit 255
        idx = socket.if_nametoindex(iface)
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, idx)
        print(f"\nSending RA every {a.interval}s on {iface}.")
        print("On the phone: turn Wi-Fi off and on, then Settings > Wi-Fi > (i) > IPv6 should show a")
        print(f"{str(lan.network_address)[:-2]}... address and this Mac as the router. Then add your devices.")
        print("Press Ctrl+C when you are done (everything is rolled back).")
        next_check = time.time() + 30
        while True:
            s.sendto(ra, ("ff02::1", 0, 0, idx))
            time.sleep(a.interval)
            if time.time() >= next_check:  # the hub's link-local address can change; keep the route valid
                next_check = time.time() + 30
                if not ll_alive(ll, iface):
                    print(f"! {ll} stopped answering, looking for the hub again ...")
                    found = [h for h in discover(Asker(iface, ip4)) if h["host"].lower() == hub["host"].lower()]
                    new = pick_ll(derive(found[0])[2], iface, fallback=False) if found else None
                    if new and new != ll:
                        sh("route", "delete", "-inet6", tnet, "-prefixlen", "64")
                        r = sh("route", "add", "-inet6", tnet, "-prefixlen", "64", f"{new}%{iface}")
                        if r.returncode == 0:
                            ll = new
                            print(f"Route moved to {ll}")
                    elif new is None:
                        print("! hub not found yet, will retry")
    except KeyboardInterrupt:
        pass
    finally:
        if s is not None and idx is not None:
            print("\nTelling Wi-Fi clients to forget this Mac as a router (final RA with lifetime 0) ...")
            for _ in range(3):
                try:
                    s.sendto(ra_bye, ("ff02::1", 0, 0, idx))
                except OSError:
                    break
                time.sleep(0.3)
        print(f"Rolling back: ip6.forwarding -> {old_fwd}, removing route")
        sh("sysctl", "-w", f"net.inet6.ip6.forwarding={old_fwd}")
        sh("route", "delete", "-inet6", tnet, "-prefixlen", "64")
        if caff:
            caff.terminate()


if __name__ == "__main__":
    main()

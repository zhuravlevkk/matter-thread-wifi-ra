# matter-thread-wifi-ra

**Fix for "Pairing failed" when adding Matter-over-Thread devices (IKEA DIRIGERA and other Thread border routers) from a phone** — when the real cause is that your router's Wi-Fi never delivers the border router's IPv6 Router Advertisements to your phone.

Keywords: IKEA DIRIGERA, IKEA Home smart, Matter over Thread, "Pairing failed", "Unable to add accessory", Thread border router, IPv6 RA, Route Information Option, OMR prefix, iOS.

> **Status: workaround, tested on exactly one setup.** It made pairing work for one person after a year of failures (two IKEA BILRESA buttons, a dial and an air-quality sensor paired with `thread_ra.py` running, and kept working after it was stopped). The root-cause diagnosis is inferred from indirect evidence (see [Limitations](#limitations)). Reports from other setups (working or not) are very welcome — please open an issue.

## TL;DR

On a Mac connected to the same Wi-Fi as your hub and phone:

```bash
curl -O https://raw.githubusercontent.com/zhuravlevkk/matter-thread-wifi-ra/main/thread_ra.py
sudo python3 thread_ra.py
```

Then toggle Wi-Fi off/on on the phone and pair your devices. Ctrl+C when done — everything is rolled back. No configuration: the script finds the hub, its LAN prefix, its link-local address and the Thread prefix by itself.

**New to this? Read the [step-by-step guide](docs/GUIDE.md)**: it explains how to check that this is your problem, what you should see at each step on the Mac and the iPhone, and has a troubleshooting table.

(`python3 thread_ra.py --dry-run` only discovers and prints the values, needs no root and changes nothing. If macOS asks whether Python may accept incoming connections, allow it — it needs to receive the hub's mDNS answers.)

## Tested setup

| | |
|---|---|
| Hub | IKEA DIRIGERA, firmware 2.975.4 (Matter controller 26.4.0, Thread 1.4.0) |
| Router | Technicolor CGA2121 (ISP DOCSIS modem/router, no IPv6/multicast/isolation settings in the UI) |
| Phone | iPhone, iOS 27.2.1, IKEA Home smart app 1.75 |
| Helper | a Mac (macOS) on the same Wi-Fi |
| Devices | IKEA Matter-over-Thread buttons, a rotary dial and a CO2/humidity/temperature sensor |

## The problem

Commissioning a Matter-over-Thread device has two steps: the phone finds the device over Bluetooth, then the phone must talk to it **over IPv6** through the Thread border router (your hub). For that the phone needs an IPv6 route to the Thread network. That route normally arrives in IPv6 Router Advertisements (RAs) from the border router.

In the failing setup:

- On the **wired** LAN the hub's RAs arrive fine: a wired PC has a ULA address (`fdxx:…`) and a route to the Thread prefix.
- On **Wi-Fi** they never arrive: the iPhone shows only `fe80::…` under Settings → Wi-Fi → (i) → IPv6, with an empty "Router" field. mDNS over Wi-Fi still works, so everything *looks* healthy.
- The phone has no route to Thread → commissioning fails at the last step with "Pairing failed" / "Unable to add accessory".

The workaround: the Mac on the same Wi-Fi temporarily sends the RAs itself (prefix + route to Thread) and forwards IPv6 to the hub. The phone gets an address in the hub's network and a route to Thread via the Mac.

## Do you have the same problem?

All of these should be true:

1. Pairing fails *after* the "Setting up" step, the device is visible over Bluetooth.
2. iPhone → Settings → Wi-Fi → (i): IPv6 section has only `fe80::…` and no router.
3. A computer on **Ethernet** in the same network *does* have a `fd…` address and a `fd…/64` route to the hub (Windows: `Get-NetRoute -AddressFamily IPv6`; Linux: `ip -6 route`).

If point 3 fails too, the hub isn't sending RAs at all — this is a different problem and this repo won't help.

## How it works

1. **Discovery (mDNS, no dns-sd needed).** The script asks for `_meshcop._udp` services. The border router's answer contains everything needed:
   - the host's AAAA records → hub link-local address (`fe80::…`) and LAN ULA prefix;
   - the `omr=` TXT field → the Thread off-mesh-routable `/64` (1 byte prefix length + prefix).
2. **Setup.** `net.inet6.ip6.forwarding=1`, and a route `Thread /64 via hub link-local%iface`.
3. **RAs.** Every 5 s on the Wi-Fi interface: router lifetime 1800 s, Prefix Information (LAN `/64`, on-link + autonomous) and Route Information (Thread `/64`).
4. **Rollback** on Ctrl+C/SIGTERM: the script first sends a final RA that withdraws what it announced (router lifetime 0, and a Route Information option with lifetime 0 for the Thread `/64`), so the phone stops treating the Mac as a router and drops the Thread route right away instead of after up to 1800 s. Then forwarding is restored to its previous value and the route is removed. The LAN ULA prefix is not withdrawn (it is the hub's own network); the address the phone made from it simply ages out. A hard kill (`kill -9`) can't send this final RA, so in that case clients forget the Mac within the 1800 s lifetime.

### Options

```
--dry-run        discover and print only
--iface en0      Wi-Fi interface (default: the default-route interface)
--hub TEXT       choose a border router when several are found
--prefix / --thread / --hub-ll    override any auto-detected value
```

### If the script is killed hard

Ctrl+C, closing the terminal and `kill` (SIGTERM/SIGHUP) all roll back automatically. A hard kill (`kill -9`) or a crash cannot run any cleanup, so IPv6 forwarding stays on and the route stays until you remove them (below) or reboot the Mac: neither setting survives a reboot, and starting the script again also replaces a stale route. Power loss on the Mac just resets everything.

### Manual rollback

```bash
sudo sysctl -w net.inet6.ip6.forwarding=0
sudo route delete -inet6 <thread prefix, e.g. fdb0:973a:1c51:1::> -prefixlen 64
```

### Verifying the RAs are on the air

```bash
sudo tcpdump -i en0 -vv 'icmp6 and ip6[40] == 134'
```

You should see `router advertisement` with `router lifetime 1800s`, a `prefix info` option (on-link, auto) and a `route info` option.

## Notes from debugging

- A **router lifetime of 0** in the RA (route option only) was ignored by iOS — no address, no route. Lifetime 1800 worked.
- The Mac must forward packets and have a route to the Thread prefix via the hub's link-local address; otherwise the phone has a route but packets die at the Mac.
- **The hub's link-local address changes** (observed after a reboot of the hub, and a hub can have several at once). A route set by hand to a stale one makes pairing die mid-way. `thread_ra.py` picks a live one at start-up and re-checks it every 30 seconds while running, moving the route if the address changes. If you reboot the hub while pairing, give it a minute; if the script says it can't find the hub, restart it.
- A hub can have **several link-local addresses**, and only some of them answer. If the route to Thread points at a dead one, the Mac replies to the phone with ICMPv6 "destination unreachable" for the device address (visible in `tcpdump`) and pairing times out. The script pings every link-local address the hub advertises and uses one that replies.
- **What a healthy pairing looks like** on `rvi0` (phone mirrored to the Mac): within about two seconds, ~15 UDP packets in both directions between the phone and the device's `fdb0…` address on port 5540 (sizes like 203/26/534/378/… for the first session, then 98/26/174/96/131/… for the second). Replies from the device are what's missing in a failed attempt: the phone sends the same 98-byte packet again and again and nothing comes back.
- You may see ICMPv6 "destination unreachable" from the Mac for addresses like `2620:149:…` (Apple's IPv6 internet servers). That is normal: the phone tries IPv6 internet through the Mac, the Mac refuses immediately, and the phone falls back to IPv4.
- Battery devices (buttons, dials) poll their parent only every ~10 s, so `ping` to them proves nothing. To see which Matter nodes the hub knows, use `dns-sd -Z _matterc._udp local` (nodes waiting to be commissioned) and `dns-sd -B _matter._tcp local` (commissioned ones).
- To see what the phone does, mirror it to the Mac over USB: `rvictl -s <UDID>` creates `rvi0`; `sudo tcpdump -i rvi0 -n 'ip6 and not port 5353'` shows its Matter traffic (UDP port 5540) and any ICMPv6 "destination unreachable" from the Mac.
- Thread end devices are often sleepy; don't use `ping` to them as a health check.

## Limitations

- **One tested setup.** Other modems/APs/phones may behave differently. The claim "the modem doesn't forward RAs to Wi-Fi" is inferred (RAs seen on Ethernet, not on Wi-Fi; the admin UI had no relevant switch), not proven at the packet level on the modem.
- **After pairing the script is not needed** (verified on the tested setup: the devices kept working once the script was stopped), but that is one setup and a short observation, not a long-term test.
- The auto-discovery relies on the border router publishing `omr=` in its `_meshcop._udp` TXT record (the DIRIGERA does). If yours doesn't, pass `--thread` by hand (the `/64` route to the hub in a wired PC's routing table).
- While running, the Mac acts as an IPv6 router for all Wi-Fi clients (ULA only, no IPv6 internet). Run it only on your own network and only while pairing. RAs are unauthenticated, like any home-network RA.
- macOS only. On Linux the same idea works with `radvd` (PIO + RIO + `AdvDefaultLifetime > 0`) plus IPv6 forwarding and an `ip -6 route add`, but that is untested here.
- Don't reset the hub's Thread network unnecessarily — devices would have to be re-added.

## Permanent fixes

- Put your own access point (bridge mode) in place of the modem's Wi-Fi, ideally one that passes multicast/RAs properly.
- Pair from a phone connected via a USB-C Ethernet adapter.
- Ask your ISP for a bridge-mode modem.

## License

MIT

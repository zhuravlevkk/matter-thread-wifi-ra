# matter-thread-wifi-ra

**Fix for "Pairing failed" when adding Matter-over-Thread devices (IKEA DIRIGERA and other Thread border routers) from a phone** — when the real cause is that your router's Wi-Fi never delivers the border router's IPv6 Router Advertisements to your phone.

Keywords: IKEA DIRIGERA, IKEA Home smart, Matter over Thread, "Pairing failed", "Unable to add accessory", Thread border router, IPv6 RA, Route Information Option, iOS.

> **Status: workaround, tested on exactly one setup.** It made pairing work for one person after a year of failures. The root-cause diagnosis is inferred from indirect evidence (see [Limitations](#limitations)). Reports from other setups (working or not) are very welcome — please open an issue.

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

The workaround: a Mac on the same Wi-Fi temporarily sends the RAs itself (prefix + route to Thread) and forwards IPv6 to the hub. The phone gets an address in the hub's network and a route to Thread via the Mac.

## Do you have the same problem?

All of these should be true:

1. Pairing fails *after* the "Setting up" step, the device is visible over Bluetooth.
2. iPhone → Settings → Wi-Fi → (i): IPv6 section has only `fe80::…` and no router.
3. On the Mac, Wi-Fi has no IPv6 default/ULA route: `netstat -rn -f inet6 | grep en0` shows only link-local stuff.
4. A computer on **Ethernet** in the same network *does* have a `fd…` address and a `fd…/64` route to the hub (Windows: `Get-NetRoute -AddressFamily IPv6`; Linux: `ip -6 route`).

If point 4 fails too, the hub isn't sending RAs at all — this is a different problem and this repo won't help.

## Find your parameters

| Variable | How to find it |
|---|---|
| `LAN_PREFIX` | The ULA `/64` of your LAN: take the `fd…` address of the wired PC (or the hub), keep the first four groups, add `::/64`. |
| `THREAD_PREFIX` | The `fd…/64` route towards the hub in the wired PC's IPv6 routing table. |
| `HUB_LL` | The hub's `fe80::…` address: `dns-sd -Z _meshcop._udp local` shows the hub's host name (`xxxx.local`), then `dns-sd -G v6 xxxx.local`. `dns-sd` never exits on its own — Ctrl+C once the lines appear. |
| `IFACE` | `networksetup -listallhardwareports`, usually `en0`. |

## Usage (macOS)

```bash
git clone https://github.com/<you>/matter-thread-wifi-ra && cd matter-thread-wifi-ra
cp config.example.env config.env      # fill in your values
sudo ./start.sh
```

`start.sh` enables IPv6 forwarding, adds a route to the Thread prefix via the hub, keeps the Mac awake (`caffeinate`), runs `ra.py`, and **rolls everything back on Ctrl+C**.

Then:

1. On the phone: toggle Wi-Fi off/on, open Settings → Wi-Fi → (i). IPv6 should now show a `fd…` address and the Mac as "Router".
2. Add your devices in the app, one at a time, close to the hub.
3. Done? Ctrl+C in the terminal.

### Manual rollback (if the terminal was killed)

```bash
sudo sysctl -w net.inet6.ip6.forwarding=0
sudo route delete -inet6 <THREAD_PREFIX network> -prefixlen 64
```

### Verifying the RAs are on the air

```bash
sudo tcpdump -i en0 -vv 'icmp6 and ip6[40] == 134'
```

You should see `router advertisement` with `router lifetime 1800s`, the `prefix info` option (on-link, auto) and a `route info` option.

## Notes from debugging

- A **router lifetime of 0** in the RA (i.e. "I'm not a default router", route option only) was ignored by iOS — no address, no route. Lifetime 1800 worked.
- The Mac must forward packets (`net.inet6.ip6.forwarding=1`) and have a route to the Thread prefix via the hub's link-local address; otherwise the phone has a route but packets die at the Mac.
- Thread end devices are often sleepy; don't use `ping` to them as a health check.

## Limitations

- **One tested setup.** Other modems/APs/phones may behave differently. The claim "the modem doesn't forward RAs to Wi-Fi" is inferred (RAs seen on Ethernet, not on Wi-Fi; the admin UI had no relevant switch), not proven at the packet level on the modem.
- **Only commissioning was verified.** Whether devices keep working after the script is stopped has not been tested; it is expected (the app talks to the hub, the hub talks to Thread), but unverified.
- While running, the Mac acts as an IPv6 router for all Wi-Fi clients (ULA only, no IPv6 internet). Run it only on your own network and only while pairing. RAs are unauthenticated, like any home-network RA.
- macOS only. On Linux the same idea works with `radvd` (PIO + RIO + `AdvDefaultLifetime > 0`) and `sysctl net.ipv6.conf.all.forwarding=1` plus `ip -6 route add`, but that is untested here.
- Don't reset the hub's Thread network unnecessarily — devices would have to be re-added (and you'd need this again).

## Permanent fixes

- Put your own access point (bridge mode) in place of the modem's Wi-Fi, ideally one that passes multicast/RAs properly.
- Pair from a phone connected via a USB-C Ethernet adapter (iPhone 15+).
- Ask your ISP for a bridge-mode modem.

## Files

- `start.sh` — setup, run and rollback.
- `ra.py` — RA sender (Python 3 standard library only).
- `config.example.env` — example parameters.

## License

MIT

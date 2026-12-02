# Step-by-step guide

For people who just want their IKEA (or other Matter-over-Thread) devices to pair and don't care about IPv6. If you want the theory, read the [README](../README.md).

You need:

- a **Mac** on the **same Wi-Fi** as your phone and the hub (it stays on only while you pair),
- the **Terminal** app and an admin password for `sudo`,
- Python 3 (`python3 --version` in Terminal; if macOS offers to install the developer tools, accept),
- an iPhone (the steps were verified on iOS 27 with the IKEA Home smart app; Android untested).

Takes about 15 minutes including a coffee.

---

## 0. Make sure this is your problem

Do these checks before touching anything.

1. You add a Matter-over-Thread device (IKEA BILRESA, ALPSTUGA, TIMMERFLOTTE, …) with a **DIRIGERA hub**, and the app goes through "Connecting" / "Setting up" and ends with **Pairing failed** (or a code such as `E2489` appears).
2. On the iPhone open **Settings → Wi-Fi → (i) next to your network** and scroll to the **IPv6 address** block.
   - Problem present: the only address starts with `fe80::` (or there is none), and "Router" is empty.
   - Healthy: there is also an address starting with `fd…` and a router.
3. (Optional, if you have a PC on Ethernet) On Windows run `Get-NetRoute -AddressFamily IPv6` in PowerShell. If you see a route `fd….::/64` going to the hub, the hub *does* announce the Thread network, and only your Wi-Fi fails to pass it on. That is exactly what this repo fixes.

If your iPhone already shows a `fd…` address, your problem is something else; the rest of this guide will probably not help.

---

## 1. Download and check the script (nothing is changed yet)

Open Terminal on the Mac and run:

```bash
cd ~
curl -fsSLO https://raw.githubusercontent.com/zhuravlevkk/matter-thread-wifi-ra/main/thread_ra.py
python3 thread_ra.py --dry-run
```

If macOS asks "Do you want the application Python to accept incoming network connections?", click **Allow** (the script has to receive the hub's answers).

You should see something like:

```
Interface: en0
Looking for a Thread border router via mDNS ...
Hub:            DIRIGERA #589C (gw2-xxxxxxxxxxxx.local)
LAN prefix:     fd05:….::/64
Thread prefix:  fdb0:….::/64
Hub link-local: fe80::….
Dry run: nothing changed.
```

All four values are found automatically; you never type them. If you get `No border router found`, see [Troubleshooting](#troubleshooting).

---

## 2. Start it

```bash
sudo python3 thread_ra.py
```

Type your Mac password (nothing is shown while typing). The script prints the same values and then `Sending RA every 5s …`. **Leave this window open and do not let the Mac sleep** (the script already prevents sleep while it runs). While it runs, your Mac behaves as a small IPv6 router for your Wi-Fi.

---

## 3. Check the iPhone

1. Turn Wi-Fi **off and on** on the iPhone.
2. **Settings → Wi-Fi → (i) → IPv6 address.** Now you should see:
   - an address starting with **`fd…`**,
   - "Router": an `fe80::…` address (that is your Mac).

If you see it, the phone now has a route to the Thread network. If not, see [Troubleshooting](#troubleshooting).

---

## 4. Add the devices

Do it one device at a time, with the device **right next to the hub**.

1. **Fully close** the IKEA Home smart app (swipe it away) and open it again. Remove any half-added entry for this device.
2. **Reset the device** so it starts clean. For the BILRESA remotes: open the back cover, hold the middle (pairing) button for about **10 seconds**, release when the **amber LED pulses**. Do not press anything else (4 or 8 presses switch it into other modes).
3. Add it in the app as usual (scan the QR code).
4. Wait for **Connecting → Setting up → done**.

If one attempt fails, repeat from step 1 (close the app, reset the device). Failed attempts can leave a stale record for the device in the hub; a clean retry with the script running has worked in testing.

---

## 5. Stop and verify

1. Add **all** your devices while the script is running.
2. In the Terminal window press **Ctrl+C**. The script prints `Rolling back …` and restores the Mac.
3. Press the buttons / check the sensor in the app and confirm they work. They do: once a device is added, the app talks to the hub and the hub talks to Thread, so the Mac is no longer involved (verified on the tested setup; if you find otherwise, please open an issue).

You only need the script when **adding** devices (or re-adding after a reset).

If you reboot the hub, its link-local address changes; the script will find the new one when started and also re-checks it every 30 seconds while running.

---

## Troubleshooting

| What you see | Likely reason | What to do |
|---|---|---|
| `No border router found` | The Mac is on a different network/VLAN than the hub, or Python's incoming connections were blocked | Same Wi-Fi as the hub; allow Python in the firewall prompt; System Settings → Network → Firewall → Options. Retry. |
| `Could not determine: Thread prefix` | Your border router doesn't publish `omr=` | Pass it by hand: `--thread fdXX:XXXX:XXXX:1::/64` (from the route on a wired PC) |
| `Several border routers found` | You have more than one Thread border router | `--hub <text from the name>` |
| `Needs root` | Forgot `sudo` | `sudo python3 thread_ra.py` |
| iPhone still shows only `fe80::` | The RAs aren't reaching the phone | Toggle Wi-Fi on the phone; confirm the Mac is on the same Wi-Fi (not Ethernet); try `--iface en0` explicitly |
| Pairing fails right away, even with the script | The device wasn't reset cleanly, or the app is stuck on an old attempt | Close the app completely; hold the device's button 10 s until amber pulses; retry |
| Pairing hangs on "Connecting" | The route to the hub points to a dead address (typically after a hub reboot) | Stop the script and start it again; it picks a live address |
| After reboot of the hub nothing pairs | Same as above | Restart `thread_ra.py` |

Still stuck? See "Notes from debugging" in the [README](../README.md) (how to watch the phone's traffic from the Mac with `rvictl`/`tcpdump`) and open an issue with the output.

---

## Is this safe?

- Everything is temporary: IPv6 forwarding is switched on only while the script runs and restored on exit (also on Ctrl+C). Manual rollback commands are in the README.
- The script only sends Router Advertisements on your own Wi-Fi network and talks to your own hub. It does not change anything on the hub, the router or the phone.
- RAs are unauthenticated, like any home network. Don't run it on a network you don't control.

## Permanent fix

If your router's Wi-Fi drops these announcements, the clean solution is an access point/router that passes IPv6 Router Advertisements to Wi-Fi clients correctly (or a separate Wi-Fi access point in bridge mode). This script is the quick way to get your devices added without buying anything.

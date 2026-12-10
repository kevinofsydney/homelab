# Internet exposure audit

This records what the homelab exposes to the internet and how to check it. The daily [exposure watch](../proxmox/exposure-watch/README.md) repeats the automated parts. Real addresses and device names stay out of this file. Use the `config/site.json` keys or describe the device.

## 2026-12-10 audit (read-only, from the operator's Windows desktop on the home LAN)

| Check | Result |
| --- | --- |
| Home public IPv4 in Shodan InternetDB | **Port 6881 open** (BitTorrent). No other ports, no vulnerability tags. |
| Home public IPv6 | None. The connection has no IPv6 from the desktop, so there is no IPv6 inbound path to check from there. |
| Router UPnP | **On.** Seven mappings: TCP and UDP 6881 to the QNAP (MAC vendor QNAP Systems, description `libtorrent/1.2.18`). UDP 9308 to an unidentified LAN device that was offline at the time. Five Tailscale UDP mappings to port 41641 (expected). |
| Plex Remote Access (32400) | No UPnP mapping and not seen by Shodan. Remote access is either off or relayed. Check in Plex settings. |
| Media VM qBittorrent | Not the source. It publishes nothing beyond loopback, its router mapping is off, and it runs libtorrent 2.x. |
| Tailscale Funnel | Off on the desktop (no Funnel capability in tailnet policy) and on the Hermes VM. The other VMs were not checked from the desktop because the SSH host keys verified for them are bound to their LAN addresses. The exposure watch covers them through the guest agent once installed. |
| Hermes VM IPv6 | Holds 2 global IPv6 addresses even though the home IPv6 egress test from the desktop found none. The exposure watch will look these up. |

**Conclusion.** A torrent client on the QNAP has used UPnP to make the NAS reachable from the internet on port 6881. The rest of the homelab exposes nothing. The listener is only the torrent peer port, not the QNAP admin interface. Even so, the QNAP is the device with the worst internet-exposure history (Deadbolt and Qlocker ransomware), and an unattended UPnP opening is exactly how such exposure accumulates.

## 2026-12-10 fixes (owner, same day)

- **Router UPnP turned off.** A `--upnp-only` check from the desktop then found no UPnP responder, where the same check had read seven mappings earlier that day. All automatic forwards, including 6881 to the QNAP, are gone.
- **The UDP 9308 device is the games console.** It already had a DHCP reservation. With UPnP off, its network test reports NAT Type 2, so no manual forward was added.
- **Router IPv6 is not enabled.** No IPv6 inbound path exists.
- **QNAP Download Station and myQNAPcloud turned off.**
- **Plex Remote Access is off** ("Not available outside your network"). Remote playback is to go over Tailscale instead (see the [media runbook](media-stack.md)).

- **Plex over Tailscale verified.** A phone off Wi-Fi with Tailscale on played from Plex after the tailnet range was added to Plex's LAN Networks.
- **Exposure watch files installed on the Proxmox host** (fetched with curl). Its first `--dry-run` reported only the Shodan InternetDB listing of 6881 on the home IPv4, which is stale after UPnP was turned off. It found no UPnP mappings, no Funnel in any running VM and no flagged VM IPv6 address. The matcher and timer are not yet enabled.

- **Router reviewed by the owner:** no manual port forwards or DMZ, remote management off, WPS off, firmware checked.
- **Exposure watch enabled.** Matcher `exposure-watch-alerts` and `exposure-watch.timer` are on. The first run delivered a Telegram alert for the stale 6881 listing. That alert showed UTF-8 bullets and arrows as mojibake, also seen in update-watch alerts, so both scripts now send ASCII.

Remaining: Shodan InternetDB still lists 6881. The watch sends an all-clear message when the listing drops, and that message closes the audit.

Previously open: the router review of manual forwards/DMZ, remote management, WPS and firmware (owner action 4), enabling the exposure watch matcher and timer with a delivered Telegram message, and its first clean run. Shodan InternetDB may list 6881 for about a week after it closed.

## Owner actions

These need the owner at the device UIs. None has been done.

1. **Router: turn UPnP off.** This removes every automatic mapping at once. Tailscale keeps working, with relayed or hole-punched connections instead of mapped ones. The usual effect is a small latency increase on some direct links. If a games console then misbehaves, add a manual forward for just that device instead of turning UPnP back on.
2. **QNAP: find the torrent client** (Download Station, or a qBittorrent or Transmission app in App Center). Turn off UPnP/NAT-PMP port mapping in it. If the media VM now does the downloading, stop or uninstall the NAS client.
3. **Identify the device that held UDP 9308.** Check the router's DHCP client list for the address the watch reports.
4. **Router admin page:**
   - List manual port forwards and DMZ. Expect none.
   - Confirm remote (WAN) management is off and WPS is off.
   - Update the firmware.
   - Check the IPv6 firewall setting. Expect inbound blocked, should IPv6 ever be enabled.
5. **QNAP:** confirm myQNAPcloud remote access/DDNS and the QNAP's own UPnP router configuration (myQNAPcloud → Auto Router Configuration) are off.
6. **Plex:** confirm whether Remote Access is wanted. If it is on, choose a manual port and add it to `/etc/exposure-watch/allow.json` so the watch knows it is intended.
7. **Optional outside-in scan:** from a phone hotspot or another network, scan the home address, e.g. `nmap -Pn --top-ports 1000 <home IPv4>`. Expect every port filtered once steps 1 and 2 are done.

After steps 1 and 2, run the exposure watch with `--dry-run`, or run `--upnp-only` from the desktop, and record the result here. InternetDB may keep showing 6881 for about a week after it closes.

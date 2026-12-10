# Internet exposure alerts

Every day the Proxmox host checks that nothing in the homelab can be reached from the internet by accident. It alerts the owner on Telegram through the existing alerts bot when something can. It sends nothing while everything is closed.

Logging every probe would mostly record internet background noise: every IPv4 address is scanned many times a day, and the router drops those probes. What matters is whether anything answers. This watch checks that from three directions.

## What it reports

- **Open ports Shodan has seen** on the home public IPv4 and IPv6 addresses, and on any global IPv6 address a VM holds. It uses Shodan's free [InternetDB](https://internetdb.shodan.io/), which is refreshed roughly weekly. Shodan's known-vulnerability tags for those addresses are included.
- **UPnP port mappings on the router.** Devices such as Plex, the QNAP, torrent clients and consoles can ask the router to forward ports without anyone noticing. Tailscale's own UDP mappings to port 41641 are expected and ignored. Only authenticated tailnet peers can use them.
- **Tailscale Funnel** turned on in any running VM. Funnel publishes a service to the whole internet.
- **A check it could not complete.**

It alerts when that list changes, repeats an unchanged list weekly and sends one "all clear" message when it empties. Example:

```
Homelab internet exposure needs a look
• Router: UPnP has opened 2 port mapping(s): TCP 6881→<nas>:6881 "libtorrent/1.2.18"; UDP 6881→<nas>:6881 "libtorrent/1.2.18".
• Home IPv4: Shodan sees open port 6881 (BitTorrent).
```

Alerts name the home connection as "Home IPv4" or "Home IPv6" rather than printing the address.

## How it works

- `exposure-watch.py` runs as root on the host (`exposure-watch.timer`, 10:00 Australia/Sydney).
- **It only reads.** It finds the public address from `api.ipify.org` and `api6.ipify.org`, then looks it up in InternetDB. It reads the router's mapping table with standard UPnP queries (SSDP discovery, then `GetGenericPortMappingEntry`). It reads guests through the QEMU guest agent (`ip -6 addr`, `tailscale serve status --json`). It changes nothing on the router or the guests.
- **Outside services.** The home public address is sent to ipify and to Shodan InternetDB. The owner approved this on 2026-12-10. Nothing else about the homelab leaves the host.
- **Messages go out through Proxmox's notification system.** Type `exposure-watch` uses template `exposure-watch`. Matcher `exposure-watch-alerts` sends it to the `telegram-alerts` target, the same target the [update watch](../update-watch/README.md) uses.
- **Expected exposures** can be listed in `/etc/exposure-watch/allow.json`, e.g. `{"ports": [32400], "upnp": ["Plex Media Server"]}`. Keep this file on the host only. It is not tracked.
- **State** (the last alert) is in `/var/lib/exposure-watch/state.json`.

## Install (done 2026-12-10)

Installed by the owner on 2026-12-10. The first run delivered a Telegram alert for the stale Shodan listing of 6881. To reinstall or update, run these in the host shell. The Proxmox host has no `git`, so fetch the files with `curl` in the host shell:

```bash
mkdir -p /root/exposure-watch-src && cd /root/exposure-watch-src
for f in exposure-watch.py exposure-watch-subject.txt.hbs exposure-watch-body.txt.hbs exposure-watch.service exposure-watch.timer; do curl -fsSLO "https://raw.githubusercontent.com/kevinofsydney/homelab/main/proxmox/exposure-watch/$f"; done
install -m 0755 exposure-watch.py /usr/local/sbin/exposure-watch
install -d /etc/pve/notification-templates/default
cp exposure-watch-subject.txt.hbs exposure-watch-body.txt.hbs /etc/pve/notification-templates/default/
install -m 0644 exposure-watch.service exposure-watch.timer /etc/systemd/system/
exposure-watch --dry-run
pvesh create /cluster/notifications/matchers --name exposure-watch-alerts \
  --match-field exact:type=exposure-watch --target telegram-alerts \
  --comment 'Internet exposure findings to Telegram'
systemctl daemon-reload && systemctl enable --now exposure-watch.timer
systemctl start exposure-watch.service && journalctl -u exposure-watch.service -n 20
```

While something is exposed, the first run sends the current findings to Telegram. That message doubles as the delivery test.

## Use

- Preview without sending: `exposure-watch --dry-run`.
- Router table only, from any LAN machine with Python: `python3 exposure-watch.py --upnp-only`. On Windows, set `PYTHONIOENCODING=utf-8` first.
- Logs: `journalctl -u exposure-watch.service`.
- To stop: `systemctl disable --now exposure-watch.timer`, then `pvesh delete /cluster/notifications/matchers/exposure-watch-alerts`.
- Tests: `python3 test_exposure_watch.py`.

## Limits

- **InternetDB lags.** A newly opened port may take a week to appear, and a closed one may take a week to drop off. The UPnP check is immediate, so it catches most accidental openings first.
- **Manual port forwards and the router's own remote management are not in the UPnP table.** Check them in the router UI. See the [exposure audit](../../docs/exposure-audit.md).
- It cannot see the QNAP's or other LAN devices' Funnel or cloud-relay settings. Funnel on the NAS, myQNAPcloud and Plex Remote Access need checking in their own UIs.
- It does not scan from outside. For a full outside-in check, scan from a network outside the home, such as a phone hotspot, as described in the audit.

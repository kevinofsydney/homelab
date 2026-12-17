# Private media stack

Seerr, Radarr, Sonarr, Prowlarr and qBittorrent run in one Compose project on the proposed media VM. The existing Plex service stays on QNAP. qBittorrent is the initial downloader so the setup can use one consistent path and verify torrent hardlinks. Supply only approved sources and test media. [Media implementation runbook](../../docs/media-stack.md)

## Images and access

| Service | Pinned amd64 release | Guest loopback port |
| --- | --- | --- |
| Seerr | v3.5.2 | 5055 |
| Radarr | 7.0.3.10918-ls330 | 7878 |
| Sonarr | 4.0.20.3014-ls8 | 8989 |
| Prowlarr | 3.1.0.5799-ls171 | 9696 |
| qBittorrent | 5.3.1_v2.1.3-ls492 | 8080 |

The LinuxServer.io images use the configured non-root identity and a per-container `/run` tmpfs owned by that identity. Seerr uses its upstream UID and GID 1000. Every container port binds to guest loopback. Tailscale Serve publishes Seerr and, since 2026-12-17 with owner approval, the four admin UIs to the Tailnet only (see below). The SSH tunnel remains a fallback. Keep Plex authorization, indexer credentials, API keys and the qBittorrent password in private app state. [Seerr Docker guide](https://docs.seerr.dev/getting-started/docker/) · [LinuxServer.io non-root configuration](https://docs.linuxserver.io/misc/non-root/)

## Guest preparation and startup

1. After staging and verifying the guest, prepare the local state root, with separate app directories named for each Compose service. Own the Seerr directory as `1000:1000`. Own the other directories as the verified media UID and GID. Give the service owners read, write and directory traversal permissions.
2. Configure the dedicated NFS mount and verify its exact source with `scripts/check-mount.sh`. On the verified export, prepare `data/downloads/{incomplete,movies,tv}` and `data/media/{movies,tv}`. Keep the fallback mountpoint empty on the guest SSD. Give the media UID and GID access to those directories. The managers see the one `data` tree as `/data`; qBittorrent sees `/data/downloads` only.
3. Create a root-owned `compose/media/.env` with mode `0600` from `.env.example` on the guest. Run `sudo bash scripts/deploy-media.sh --check`. It checks the exact mount, rejects redirected paths and nested mounts, tests access as the numeric media identity, and renders Compose.
4. Install `systemd/homelab-media.service` for the checkout at `/opt/homelab` and enable it when deployment is approved. Start the unit to use the same gate. Compose has container restart disabled so it cannot auto-start against a missing mount. Verify the service, health checks and private ports.

## Admin access

Tailscale Serve on the guest publishes each UI under the guest's Tailnet name, reachable only from the Tailnet:

| UI | Tailnet URL | Serve mode |
| --- | --- | --- |
| Seerr | `https://<media-tailnet-name>/` | HTTPS 443 |
| Radarr | `http://<media-tailnet-name>:7878/` | HTTP |
| Sonarr | `http://<media-tailnet-name>:8989/` | HTTP |
| Prowlarr | `http://<media-tailnet-name>:9696/` | HTTP |
| qBittorrent | `https://<media-tailnet-name>:8080/` | HTTPS |

To apply on the guest: `sudo tailscale serve --bg --http=<port> http://127.0.0.1:<port>` for the *arr ports, and `--https=8080` for qBittorrent. To remove one: `sudo tailscale serve --http=<port> off` or `--https=<port> off`. Serve keeps this configuration across reboots.

- **Why the *arr apps use HTTP.** Radarr, Sonarr and Prowlarr build absolute `http://` login redirects. They ignore `X-Forwarded-Proto`, because Docker's port proxy makes requests arrive from the bridge gateway rather than loopback. Behind HTTPS Serve, that redirect lands on an HTTPS-only port and fails. The Tailnet's WireGuard link already encrypts the plain-HTTP Serve traffic. qBittorrent uses relative redirects, so it stays on HTTPS.
- **Login enforcement.** It was checked before publishing. The *arr apps use Forms authentication with "Authentication Required: Enabled", so proxied loopback requests cannot bypass login. qBittorrent's localhost bypass is off. Over the Tailnet, unauthenticated pages redirect to the login page, the APIs return 401 or 403, and a qBittorrent login through Serve succeeds.
- **Who can connect.** The guest's effective packet filter admits every device on the owner's Tailnet account, which includes household devices signed in to that account. Each app's own login is the remaining control. To limit the admin ports to specific devices, add a Tailnet policy grant.
- **Client DNS.** A client needs "Use Tailscale DNS" enabled to resolve the name. Otherwise use the guest's Tailnet address, which works for the HTTP ports. The HTTPS ports will then show a certificate name warning.

### SSH tunnel fallback

Each web UI is still bound to loopback on the guest, so an SSH tunnel also works. On Windows, `scripts/media-tunnel.ps1` runs one: use `-Install`, `-Status` or `-Uninstall`. It registers a per-user task that starts at logon and re-launches every 5 minutes if it has stopped, and reconnects after sleep or network loss. Then use `http://127.0.0.1:<port>`. The manual equivalent from the repository folder:

```powershell
$g = (Get-Content -LiteralPath .local/media-guest-address -Raw).Trim()
$k = (Resolve-Path .local/media-guest-known_hosts).Path
ssh.exe -N -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o "UserKnownHostsFile=$k" -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 127.0.0.1:5055:127.0.0.1:5055 -L 127.0.0.1:7878:127.0.0.1:7878 -L 127.0.0.1:8989:127.0.0.1:8989 -L 127.0.0.1:9696:127.0.0.1:9696 -L 127.0.0.1:8080:127.0.0.1:8080 "devops@$g"
```

## Owner setup checklist

Do these in order. Steps 3 and 5 depend on sources the owner has approved.

1. **Admin logins.** Radarr, Sonarr and Prowlarr first open with an "Authentication Required" dialog. Set Authentication Method to Forms (Login Page) and Authentication Required to Enabled, and choose a strong username and password. Leave Allowed Hosts empty. Keep the credentials in the owner's password manager.
2. **qBittorrent.** The Web UI password was set during startup and is stored in a root-only file on the guest. Confirm that UPnP/NAT-PMP is still disabled under Options → Connection.
3. **Sources.** In Prowlarr, add each approved indexer, then test and save it. Click Settings → Apps → Sync App Indexers. Confirm the indexers appear in Radarr and Sonarr under Settings → Indexers, and confirm that the "no indexers" health warnings clear.
4. **Quality.** Keep the `HD-1080p` profile, which is the Seerr default, or change both the app profile and the Seerr service default together.
5. **Automatic search.** In Seerr, open Settings → Services. For both the Radarr and Sonarr entries, enable automatic search, then save.
6. **Acceptance.** Request one authorised movie and one TV season. Follow each through the app queue, qBittorrent, completed-download import and `/data/media`. Then add the new NAS folders to the existing Plex libraries and keep the current folders. Finally, confirm playback and Seerr's Available status. See the [runbook](../../docs/media-stack.md).

## Application configuration

- Set the qBittorrent Web UI password on first launch and keep its authentication enabled. Set complete paths to `/data/downloads/movies` and `/data/downloads/tv` using matching categories and set `/data/downloads/incomplete` for incomplete files. Keep incoming peer ports unpublished and disable automatic router port mapping.
- Point Radarr and Sonarr to the downloader at `qbittorrent:8080` with their respective categories. Set library roots to `/data/media/movies` and `/data/media/tv`. Use the internal Compose names for Prowlarr and Seerr integrations. Leave automatic search disabled until approved sources and quality profiles are set.
- Connect Seerr to the existing Plex endpoint after administrative access is verified. Add only new, tested folders to Plex after confirming permissions and preserving both existing folder mappings. Validate a movie and a TV request, one disposable hardlink import, restart recovery and missing-NAS refusal. [Deployment and acceptance steps](../../docs/media-stack.md)

## Backup, restore and rollback

Stop the media unit before taking a consistent copy of local app state, including its private configuration and databases. Store copies in the approved protected backup destination and keep bulk media under its existing NAS storage policy. Include the VM in the existing backup job when authorised. For a restore, use isolated access, an independent test export and the same path and identity checks. Verify app state and integrations before switching back.

For an upgrade, record the running digests, take a consistent backup, review upstream migrations and test the new digest set before recreating services. To roll back deployment, disable private Serve for this service and stop the unit. If an upgrade migrated local data, restore the matching pre-upgrade state and image digests together. Leave the existing Plex paths and stored media in place.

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

The LinuxServer.io images use the configured non-root identity and a per-container `/run` tmpfs owned by that identity. Seerr uses its upstream UID and GID 1000. Every port binds to guest loopback. Use an SSH tunnel for administration. After reviewing Tailnet policy, publish only Seerr through private Tailscale Serve. Keep Plex authorization, indexer credentials, API keys and the qBittorrent password in private app state. [Seerr Docker guide](https://docs.seerr.dev/getting-started/docker/) · [LinuxServer.io non-root configuration](https://docs.linuxserver.io/misc/non-root/)

## Guest preparation and startup

1. Once the capacity gate passes and the guest is provisioned, prepare the local state root, with separate app directories named for each Compose service. Own the Seerr directory as `1000:1000`. Own the other directories as the verified media UID and GID. Give the service owners read, write and directory traversal permissions.
2. Configure the dedicated NFS mount and verify its exact source with `scripts/check-mount.sh`. On the verified export, prepare `data/downloads/{incomplete,movies,tv}` and `data/media/{movies,tv}`. Keep the fallback mountpoint empty on the guest SSD. Give the media UID and GID access to those directories. The managers see the one `data` tree as `/data`; qBittorrent sees `/data/downloads` only.
3. Create a root-owned `compose/media/.env` with mode `0600` from `.env.example` on the guest. Run `sudo bash scripts/deploy-media.sh --check`. It checks the exact mount, rejects redirected paths and nested mounts, tests access as the numeric media identity, and renders Compose.
4. Install `systemd/homelab-media.service` for the checkout at `/opt/homelab` and enable it when deployment is approved. Start the unit to use the same gate. Compose has container restart disabled so it cannot auto-start against a missing mount. Verify the service, health checks and private ports.

## Application configuration

- Set the qBittorrent Web UI password on first launch and keep its authentication enabled. Set complete paths to `/data/downloads/movies` and `/data/downloads/tv` using matching categories and set `/data/downloads/incomplete` for incomplete files. Keep incoming peer ports unpublished and disable automatic router port mapping.
- Point Radarr and Sonarr to the downloader at `qbittorrent:8080` with their respective categories. Set library roots to `/data/media/movies` and `/data/media/tv`. Use the internal Compose names for Prowlarr and Seerr integrations. Leave automatic search disabled until approved sources and quality profiles are set.
- Connect Seerr to the existing Plex endpoint after administrative access is verified. Add only new, tested folders to Plex after confirming permissions and preserving both existing folder mappings. Validate a movie and a TV request, one disposable hardlink import, restart recovery and missing-NAS refusal. [Deployment and acceptance steps](../../docs/media-stack.md)

## Backup, restore and rollback

Stop the media unit before taking a consistent copy of local app state, including its private configuration and databases. Store copies in the approved protected backup destination and keep bulk media under its existing NAS storage policy. Include the VM in the existing backup job when authorised. For a restore, use isolated access, an independent test export and the same path and identity checks. Verify app state and integrations before switching back.

For an upgrade, record the running digests, take a consistent backup, review upstream migrations and test the new digest set before recreating services. To roll back deployment, disable private Serve for this service and stop the unit. If an upgrade migrated local data, restore the matching pre-upgrade state and image digests together. Leave the existing Plex paths and stored media in place.

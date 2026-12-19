# Self-hosted n8n

## Disk-full recovery

On 19 December 2026 AEDT the 04:30 image job stopped the stack after the host reboot. Copying the 3.5 GiB SQLite database filled the guest root filesystem. Docker could not mount the old container to restart it. Serve returned 502 with the peer still online. Check the guest journal for `homelab-auto-update`, Docker state errors, free bytes, image inventory and rollback sets.

With approval we removed six unused n8n images, keeping the running, previous and pending versions. This freed about 12 GiB. We started the existing pinned container and then the relay after readiness. Verify loopback and private HTTPS readiness, both containers, relay polling and monitoring. No backup retention change. The incomplete legacy copy without a manifest remains on disk and must never be used for restore.

The deployed updater requires 6 GiB free before pulling n8n and the selected files plus 3 GiB free before stopping and again before copying. File backups are staged before publication. Monitor image and database growth if the gate blocks updates. Review unused images individually before approved cleanup. To revert, restore the saved pre-recovery updater with root-only execution permissions.

**Status: n8n running (tailnet only); relay, owner setup and migration pending.** Live progress is in [Deployment evidence](#deployment-evidence). On 2026-11-24 the owner asked to move the cloud n8n workflows to the homelab, after the cloud plan's monthly execution cap became a limit. This README is the deployment plan and runbook. Every step marked **approval** changes running infrastructure, networks, credentials or backups and needs the owner's explicit go-ahead under [`AGENTS.md`](../../AGENTS.md). Steps 1–7 have run except the backup mount and the relay.

## Design

| Concern | Decision |
| --- | --- |
| Placement | A dedicated VM (next unused ID) cloned from the Ubuntu 24.04 template with `scripts/clone-application-vm.sh`: **2 vCPU, 3 GiB RAM, 40 GiB disk**. Kept apart from Paperless and Immich because it holds Google, model-provider and Telegram credentials. Confirm free host memory first: VMs 100, 101 and 120 have 8 GiB each and VM 130 has 4 GiB. |
| Inbound | **No public ingress.** Nothing on the internet can reach the VM. Telegram updates arrive through the relay below, using outbound polling only. [Bot protection](../../docs/bot-protection.md) therefore does not apply. |
| Outbound | Proxmox VM firewall, same model as Hermes: public internet allowed, every private range and IPv6 rejected, with exceptions only for DNS to the router and NFS to the NAS ([`n8n.fw.example`](../../proxmox/firewall/n8n.fw.example)). Inbound is SSH from the operator device only. |
| DNS | Containers use `N8N_DNS_PRIMARY` (router DNS, permitted by the VM firewall) with `N8N_DNS_SECONDARY` (`1.1.1.1`) as a public fallback in `compose.yml`, instead of relying solely on Tailscale's NextDNS DoH resolver (`100.100.100.100`). |
| Editor, API and MCP | Port 5678 is bound to loopback. It is reached through `tailscale serve` (HTTPS, tailnet only) or an SSH tunnel. Hermes reaches the MCP endpoint through one tailnet grant to this VM's HTTPS port, following the [Immich monitoring](../../docs/immich-monitoring.md) pattern. Turn on two-step login for the n8n owner account. |
| Telegram | `telegram-relay` long-polls Telegram and posts allowed updates (message and button press, owner user ID only) to a local n8n Webhook node with an `x-relay-secret` header. The router workflow's Telegram Trigger is replaced by that Webhook node and a step that unwraps the request body, so downstream nodes keep their expressions. Delivery is at-least-once. |
| Google sign-in | The owner's own Google Cloud OAuth client. Redirect URI is `https://<tailscale name>/rest/oauth2-credential/callback`, which is reachable only from the owner's tailnet devices. The client is set to **In production**, so refresh tokens do not expire after 7 days. |
| Container | Pinned image digest, all capabilities dropped, `no-new-privileges`, environment access from nodes blocked, shell and file nodes excluded, community packages off, 14-day execution pruning, health check, `restart: unless-stopped`. The relay reuses the same image read-only with a 128 MiB limit. |
| Data | SQLite on the VM's SSD (`/srv/n8n/data`). Load is about 4,000 executions a month, far below where n8n recommends PostgreSQL. |
| Secrets | The bot token and relay secret are files in `/opt/homelab/n8n/secrets` (UID 1000, mode 0400), passed as Compose secrets. The n8n encryption key is generated on first start in `/srv/n8n/data/config`. **The owner copies it to a password manager that day.** Service credentials are entered by the owner in the n8n UI only. |
| Backups | `backup-n8n.sh` runs nightly once its timer is enabled. It takes an online SQLite snapshot, runs n8n's workflow export and its encrypted-credential export, and writes checksums to the dedicated QNAP share `n8n-backups` (NFS, this VM only). `prune-n8n-backups.sh` then keeps the 14 newest backups plus 8 weekly ones. A backup is about 1 MB compressed without execution history, about 9 MB with it, so retention holds well under 1 GB. An optional healthchecks.io check (`/etc/homelab/n8n-backup-healthcheck-url`) reports start, success or the exit code. |
| Monitoring | Uptime Kuma checks `/healthz` over the tailnet. `n8n-heartbeat.timer` on this VM pings an external healthchecks.io check every 5 minutes while `/healthz` answers, and its `/fail` URL when it doesn't, so a full homelab or internet outage still alerts the owner. The ping URL is a systemd credential from `/etc/homelab/n8n-heartbeat-url` (root, 0600), never in the repo. |

### Resource estimate

n8n uses about 300–600 MiB at idle and peaks during transcript and analysis runs. The relay uses under 64 MiB. The Compose limits are 1.5 GiB and 128 MiB, inside a 3 GiB VM. The database should stay under 1 GiB with 14-day pruning.

## Steps

The agent prepares source changes as PRs. The owner runs or approves everything that touches live systems.

1. **Capacity and VM (approval).** Check free host memory and storage. Run `clone-application-vm.sh` in plan mode with `APP_VM_CORES=2 APP_VM_MEMORY_MIB=3072 APP_VM_DISK_GIB=40`, then with `--apply`. Record the VM ID, address and host key in ignored `config/site.json` and `.local/known_hosts`.
2. **Firewall (approval).** Fill `n8n.fw.example` from site inventory and install it as the VM's firewall file. From inside the guest, verify that the router, NAS (except 2049), Proxmox, other VMs, the Tailscale CGNAT range and IPv6 are unreachable, and that public HTTPS works. Repeat after a reboot.
3. **Release review.** The stack is pinned to 3.6.0 on the beta track, the version the owner moved the cloud instance to on 2026-12-09, so imported workflows never use node versions this image lacks. Move to the stable track once stable reaches 3.6 or later (it was 3.5.4 on 2026-12-09). v3 lowered the Code node task timeout to 60 seconds; `N8N_RUNNERS_TASK_TIMEOUT=300` keeps the v2 limit. SSRF protection stays off by default; if it is turned on, allow `localhost` with `N8N_SSRF_ALLOWED_HOSTNAMES`, because the diagnosis workflows call the instance's own MCP endpoint. For any upgrade, read the release notes and security advisories, pin the tag and digest together in `compose.yml` for both services, and check that the image still runs as UID 1000 and ships Node's `fetch`.
4. **Stage (approval).** Add the VM to ignored `hosts.yml` under `automation`, then run `ansible-playbook ansible/playbooks/stage-n8n.yml --check --diff`, then apply. This installs packages and files only.
5. **Tailscale and backup mount (approval).** The owner enrols the VM and tags it. Update tailnet policy: owner devices may reach the VM, and Hermes may reach its HTTPS port only. Enable `tailscale serve` to `http://127.0.0.1:5678`. Create the QNAP backup export for this VM's address and verify the mount with `check-mount.sh`.
6. **Configure.** The owner copies `.env.example` to `.env` (root, 0600) and fills it in. They create the secret files with `openssl rand -hex 32` for the relay secret, and use the **production bot's** token (the owner chose a straight cutover on 2026-12-09, see the evidence below).
7. **Start (approval).** Run `deploy-n8n.sh` in plan mode, then `--apply`. Check that `docker compose ps` is healthy, that `curl -fsS http://127.0.0.1:5678/healthz` succeeds on the VM, and that port 5678 is closed from the LAN.
8. **Owner setup.** Create the owner account, turn on two-step login, and save the encryption key to the password manager. Then create the n8n API key and MCP access, and enter each service credential.
9. **Backup and restore test (approval).** Run `backup-n8n.sh --apply` once. Restore it into a throwaway VM or container using the saved key, and confirm workflows, credentials and data tables. Only then enable the backup timer with `systemctl enable --now n8n-backup.timer`.
10. **Migrate and test.** Import workflows and data tables, rebind credentials and IDs, and test against the test bot. The workflow-side changes are listed below.
11. **Cutover (approval).** The cloud workflows are already unpublished (since 2026-12-07). Re-copy rows that changed in the cloud data tables, and start the relay with the production bot token. The relay clears the cloud webhook on start. Publish the workflows in dependency order and watch the first full cycle. Keep the cloud account as a fallback until its plan ends.
12. **Monitoring.** Add the Uptime Kuma monitor and the external heartbeat check. Test that both alert.

### Workflow-side changes (separate repository)

- Router: replace the Telegram Trigger with a Webhook node (POST, the `.env` path, header-auth credential for `x-relay-secret`), followed by a step that outputs the request body. The relay already filters senders, but keep the router's own owner check.
- Replace the single community Supadata node with an HTTP Request node, so community packages can stay disabled.
- Workflows that call n8n's own API or MCP use `http://localhost:5678` from inside the container. Execution links sent to Telegram use the Tailscale editor address.
- The external heartbeat runs on the VM (`n8n-heartbeat.timer`), not in a workflow, so it needs no credential in n8n.

## Recovery and upgrades

- **Restore:** a fresh VM from steps 1–7, the latest `COMPLETE` backup, and the encryption key from the password manager. Stop n8n, gunzip `database.sqlite` into `/srv/n8n/data` (owner 1000), and write the key into `config`. Start n8n and check workflows, credentials and data tables before re-enabling schedules. If the key is lost, the database restores but every credential has to be entered again.
- **Upgrade:** back up first. Read the release notes for migrations, pin the new tag and digest for both services, apply, then check health and one representative workflow. Rolling back after a database migration needs the pre-upgrade backup, not only the old image.
- **Security updates:** follow n8n's GitHub security advisories. Patch critical issues promptly, even though the instance has no public ingress.

## Deployment evidence

Record dated evidence for each step here and in [`agents/context.md`](../../agents/context.md).

**2026-11-24 (owner authorized the migration and live changes):**

- **Step 1, done.** VM 140 `n8n` was created with `clone-application-vm.sh`, after the plan check passed (2 vCPU, 3072 MiB, 40 GiB, DHCP). The host had 12 GiB available before the clone. It reuses VM 120's operator keys. Autostart is on (`order=5,up=30`), and the VM is now in the 3-day backup job (retention unchanged).
- **Step 2, done.** The firewall from `n8n.fw.example` was installed as `140.fw` with site values. From inside the guest:
  - TCP to Proxmox 8006, home-services 22, NAS 443, router 80 and `100.100.100.100:53` was blocked
  - NAS 2049 was open
  - `api.telegram.org` and `sheets.googleapis.com` answered over HTTPS
  - IPv6 was blocked

  Not yet re-tested after a reboot.
- **Step 3, partly done.** The image is pinned to stable 2.48.8 by digest. On the VM, the image runs as UID 1000, Node v26 has `fetch`, and `n8n --version` reports 2.48.8. Moving to stable 2.49.x before import is still open.
- **Step 4, done without the backup mount.** The staging roles applied: `application_baseline`, `tailscale_client`, `docker_staged` and `n8n_staged` (`ok=36 changed=16 failed=0`). `qnap_backup_mount` was skipped because the NAS has no export for this VM yet. Docker was then enabled and started.
- **Step 6, partly done.** `.env` exists (root, 0600) with a generated webhook path. The relay secret was generated on the VM (UID 1000, 0400). Still to fill: the tailnet name, the owner's Telegram ID, the NAS backup source and the bot token.
- **Waiting on the owner:**
  - complete the Tailscale login started with `tailscale up --hostname=n8n`
  - create a QNAP NFS export for the backup share, restricted to this VM
  - provide the Telegram user ID and a test bot token

**2026-11-24 (later):** step 5, partly done. The owner approved the Tailscale login; the VM is on the tailnet as `n8n`, owned by the owner and untagged. `.env` now holds its MagicDNS name. `tailscale serve --bg --https=443 http://127.0.0.1:5678` is active (tailnet only). From Titan, a request pinned to the VM's tailnet address returned 502, as expected while n8n is stopped. Name lookup on Titan fails because of the open MagicDNS issue (todo 12), so use a hosts-file entry there. Still open in step 5: tagging, the tailnet grant for Hermes, and the NAS export.

**2026-12-09:** a read-only check over pinned SSH confirmed the VM and Docker were running. The n8n Compose service had no running or stopped container, the loopback health endpoint refused the connection, and the private HTTPS health endpoint returned HTTP 502.

**2026-12-09 (later):** the owner chose a **straight cutover** instead of the parallel run. The owner unpublished every cloud workflow on 2026-12-07 because the Google account behind the event spreadsheets reached its storage limit, so nothing writes to the cloud data tables or Drive any more. The homelab uses the production bot and the existing service accounts. The Google storage limit still has to be resolved before go-live, because the homelab writes to the same Drive. Step 3: the owner then upgraded the cloud to 3.6.0, so the stack is pinned to 3.6.0 by index digest. Registry metadata shows the amd64 image runs as user `node` with Node 26.13. The snapshots use none of the nodes v3 removed. Check `id -u` and `n8n --version` on the VM when it is pulled.

**2026-12-09 (later, owner approved starting n8n):** steps 3 and 7, n8n only.
- Installed the repository's `compose.yml`, `telegram-relay.mjs` and `deploy-n8n.sh` on the VM (root-owned); SHA-256 sums match the repository.
- Pulled the pinned 3.6.0 image. `id -u` is 1000, `n8n --version` is 3.6.0 and Node has `fetch`.
- Started the `n8n` service alone with `docker compose up -d n8n`. `deploy-n8n.sh` still refuses, by design, because the relay's bot token file is missing and `.env` still has the `N8N_BACKUP_SOURCE` placeholder. (Since 2026-12-11 the `N8N_BACKUP_SOURCE` placeholder no longer blocks `deploy-n8n.sh`; `backup-n8n.sh` still requires it.) The relay starts after the token is placed and the router is imported.
- The container is healthy. Loopback `/healthz` returned 200, port 5678 listens on 127.0.0.1 only, a request to the VM's LAN address on 5678 was refused, and `/healthz` through `tailscale serve` returned 200 from the operator device. Database migrations ran on first start, and the encryption key file exists in the data directory. The owner copies it next (step 8).

**2026-12-15 (owner approved fixes for transient DNS export error and alert silencing):**
- Added redundant container DNS (`N8N_DNS_PRIMARY` router DNS, `N8N_DNS_SECONDARY` public IPv4 fallback) to `compose.yml` and `.env.example`, staged on the n8n VM (SHA-256 verified, backups in `/root/*.pre-dns-20261215`), and applied via `deploy-n8n.sh --apply` (preserving `n8n` 3.6.4 via `auto-update.yml`). Verified `/healthz` returns `{"status":"ok"}`, container `/etc/resolv.conf` overrides nameservers with the primary/secondary pair, `dns.promises.resolve4` resolves `sheets.googleapis.com`, the Telegram relay restarted cleanly (`webhook cleared, long polling`), and Hermes MCP access remained reachable.
- Updated and published the UFC n8n helper workflows via n8n MCP: enabled real `retryOnFail` (`stopWorkflow` + 5×5 s) on Google Sheets read nodes in the expert-picks export and card-change detector, extended transient DNS error classification and auto-retry in the failure alerter, switched the incident diagnoser to `openai/gpt-6-luna` with `autoFix` enabled, and silenced Telegram notifications on auto-resolved incidents and cleared health checks while still closing them in the incidents table.

**Not yet verified:** firewall and service behaviour after a reboot, restore test, and live recurrence behavior under an upstream DNS timeout.

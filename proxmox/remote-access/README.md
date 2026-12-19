# Private host SSH

The Proxmox host runs ordinary key-only OpenSSH. The Tailscale daemon provides transport. Keep the existing LAN session open throughout setup. Have physical access for rollback. Do not enable public port forwarding, Tailscale SSH, Serve, subnet advertisements or exit-node routing.

## Installation with operator approval

1. Verify the host identity and effective sshd policy. Check for existing Tailscale state, rules and systemd overrides. Verify each operator's node identity and SSH key separately. Tailnet membership alone is insufficient. Check device approval, grants and key expiry in the admin console.
2. Replace both placeholders in `operators.nft.example` with comma-separated individual operator node addresses from the verified private inventory. Never use ranges. Install the result root-only as `/etc/homelab/operator-ssh.nft`. Run `nft --check -f /etc/homelab/operator-ssh.nft` and load it with `nft -f` before enrollment. Install `10-operator-ssh.conf` under `/etc/systemd/system/tailscaled.service.d/` and run `systemctl daemon-reload`. The drop-in reloads this dedicated table on every daemon start. Keep the firewall active. A global ruleset flush would remove this protection.
3. Follow the [signed Debian Trixie package instructions](https://pkgs.tailscale.com/stable/#debian-trixie). Verify the key against the reviewed client role checksum, use a scoped signing key and simulate installation before applying. Verify daemon startup and `nft list table inet operator_ssh`. Keep the Proxmox firewall and existing SSH policy unchanged.
4. Run `tailscale up --accept-dns=false --accept-routes=false --ssh=false --netfilter-mode=off` on the host. Complete interactive enrollment in the intended tailnet. Keep login URLs and machine credentials private. With automatic netfilter management disabled the dedicated rules are essential.
5. From an approved client, check the server fingerprint against the LAN pin. Use `ssh -o HostKeyAlias=<verified-LAN-host> -o StrictHostKeyChecking=yes root@<host-tailnet-address> qm list` with the correct known-hosts file. Verify input rule counters, LAN access and guest health. Check that direct web access over Tailscale is blocked. For the UI, use an authenticated SSH tunnel bound only to client loopback and verify the Proxmox certificate. Repeat the login over a hotspot without home Wi-Fi before travel.
6. Review the allowlist when devices change. Remove retired addresses before deleting nodes. After host recovery, restore the firewall first and enroll a fresh identity. The host configuration archive excludes daemon state in /var/lib.

## Rollback

From verified LAN or console access, run `tailscale down` and `systemctl disable --now tailscaled`. Verify the interface is absent before deleting only `inet operator_ssh` with nft. Keep other firewall tables and SSH settings intact. Remove the drop-in and vendor package source only when retiring the installation. Revoke the machine in the admin console with owner approval.

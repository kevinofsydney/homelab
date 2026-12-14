# Homelab infrastructure

**Home Assistant trial** | [Create or edit an automation](agents/handoffs/home-assistant-automations.md) | [Current deployment and rollback](docs/home-assistant.md) | [Automation register](docs/home-assistant-automations.md) | [Hermes approvals](docs/ha-approved-actions.md)

Reproducible starting point for a single Dell OptiPlex Proxmox host running three Ubuntu guests: a development VM, a home-services VM (Paperless, Uptime Kuma) and a Hermes agent VM (Telegram, n8n, GitHub). VMs are backed up to the QNAP every 3 days. Self-hosted n8n on its own VM is planned (owner request 2026-11-24), not deployed; see [the n8n plan](compose/n8n/README.md). Nothing in this repository deploys when cloned.

**Current status and handoff:** [agents/handoffs/homelab-status-2026-10-28.md](agents/handoffs/homelab-status-2026-10-28.md).

## Start here

Read [the supplied blueprint](docs/homelab-blueprint.md) with [the first implementation plan](docs/implementation-plan.md) for its reconciliation, current gaps, connectivity evidence and approval gates. The blueprint is a design reference; current repository safety rules and explicit operator authorization govern execution.

The initial development VM has been created under explicit operator approval. Read [its bootstrap evidence and remaining gates](docs/development-bootstrap.md) before provisioning; do not recreate existing guests. It is isolated from management addresses by the Proxmox firewall and tailnet policy ([dev VM isolation](docs/dev-vm-isolation-plan.md)).

A separate [home-services VM](docs/application-vm.md) runs Docker and private Paperless; see the [live handoff](agents/handoffs/paperless-deployment.md) for its current state and recovery steps. The [Hermes agent VM](docs/hermes-runbook.md) runs the owner's Telegram coding agent. [Proxmox backups](docs/proxmox-backups.md) cover all three VMs, and [QNAP access](docs/qnap-access.md) explains reaching QTS with a valid certificate. Self-hosted n8n is planned on a dedicated VM with no public ingress; [its plan and runbook](compose/n8n/README.md) list the approval gates.

For any coding agent, read [AGENTS.md](AGENTS.md), the [agent collaboration guide](agents/README.md) and [shared project context](agents/context.md) first. The repository is the durable source of context across tools, sessions and contributors.

1. Read [the installation guide](docs/install.md), [preflight checklist](docs/preflight.md) and [architecture decisions](docs/architecture.md).
2. Fill `config/site.example.json` as `config/site.json`. Fill no example with real secrets. `config/site.json` is ignored.
3. On a trusted laptop with Python 3.10+, run `python scripts/preflight.py --config config/site.json`. This performs read-only local checks.
4. Install Proxmox manually and build the Ubuntu cloud-image template using `proxmox/template.md`.
5. Export the Proxmox token and run `python scripts/provision_vm.py --config config/site.json` to inspect the plan. `--apply` is an explicit infrastructure change and requires your approval.
6. After VM boot, install local Ansible dependencies with `bash scripts/bootstrap-ansible.sh`, then run the playbook as shown in `docs/install.md` with `--check --diff`. Apply only after review.
7. QNAP backup setup is outside the current scope at the operator's request. Do not resume it until the operator asks; backup and restore acceptance remain unfinished.

`docs/install.md` has the full sequence, commands, checkpoints, and recovery steps.

The GitHub repository is private. Continue keeping actual inventory and secrets outside Git. Source validation runs in GitHub Actions; see [validation and hardware acceptance](docs/validation.md) for what those checks prove and what must be tested on the Dell.

The BinaryLane VPS that ran Hermes was destroyed; Hermes was rebuilt here. See the [rebuild handoff](agents/handoffs/ufc-hermes-rebuild.md).

See the [topology and resource diagram](docs/homelab-diagram.md) for current allocations and planned services.

## Repository map

- `config/`: example site configuration; actual configuration is ignored.
- `proxmox/`: template procedure and VM definition.
- `ansible/`: guest baseline plus separate private-access and dormant assistant-tool playbooks.
- `compose/paperless/`: private application stack, gated on its NAS mount.
- `compose/uptime-kuma/`: private status dashboard and deployment runbook.
- [Hermes runbook](docs/hermes-runbook.md): operating the Telegram coding agent on VM 101.
- `compose/n8n/`: planned private n8n stack with a Telegram long-polling relay; not deployed.
- [Plex media requests](docs/media-stack.md): Seerr and *arr stack design, host sizing and deployment runbook.
- `scripts/`: preflight, provisioning, deployment and backup validation.
- `docs/`: architecture, security, storage, recovery and upstream source notes.
- `agents/`: permission boundaries and issue-to-PR design.
- [Bot protection](docs/bot-protection.md): required private-service boundaries and future public-ingress controls.

## Boundaries

No secrets in Git. Production deployment, firewall/network changes, NAS share creation, hypervisor operations and software installed with elevated privileges require explicit review and approval. No QNAP Plex changes or public ingress is included.

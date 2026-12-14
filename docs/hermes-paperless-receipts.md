# Receipts from Hermes to Paperless

**Status: plan only, nothing built or deployed (drafted 2026-12-14 at the owner's request).** Every step marked **approval** changes running infrastructure, network policy or credentials and needs the owner's explicit go-ahead under [`AGENTS.md`](../AGENTS.md).

## Goal

The owner sends a photo or PDF of a receipt to Hermes in Telegram, and it appears in Paperless, tagged as a receipt and owned by the owner's Paperless account, without anything else to do.

## Why Hermes can't do this directly

Hermes has passwordless sudo, open internet and approvals off. The owner accepted that a prompt injection could take over VM 101, so Hermes is kept away from data stores:

- Its egress guard (`config/hermes/hermes-egress.nft.j2`) rejects every private address. The only exceptions are the Immich status port and n8n's HTTPS port.
- The tailnet policy gives `tag:hermes` no route to the home-services VM (130), where Paperless listens on its Tailscale address only.
- [Immich monitoring](immich-monitoring.md) set the rule: no Hermes credential for a real data store. A Paperless token that can read documents would put every receipt, invoice and tax document within reach of a hijacked agent.

## Design: Hermes → n8n → Paperless

| Piece | Where | What it does |
| --- | --- | --- |
| `receipt` skill (to be written, `config/hermes/skills/receipt`) | VM 101 | When the owner sends a photo or PDF with "receipt" (or `/receipt`), Hermes posts the file to the n8n webhook, reports the result and deletes its local copy. It does not need to read or describe the receipt |
| Webhook workflow | n8n VM | Receives the multipart upload, checks a shared header secret, file type (JPEG, PNG, HEIC, PDF) and size (at most 20 MB), then forwards it to Paperless |
| Paperless upload | n8n → home-services VM | `POST /api/documents/post_document/` with the `receipt` tag, using an HTTP Request node and a Paperless token stored as an n8n credential |
| `hermes-uploader` Paperless account | Paperless | Can add documents and nothing else: no view, change or delete, no admin |
| Paperless workflow | Paperless | On "document added" by `hermes-uploader`, makes the owner's account the owner of the document and adds the `receipt` tag |
| Tailnet grant | Tailscale policy | The n8n VM may reach only the Paperless port on the home-services VM |

Hermes needs no new network access: it already reaches n8n's HTTPS port, and `tailscale serve` there proxies webhook paths as well as the MCP endpoint.

### Why an add-only account

Hermes has all n8n MCP tools and can create or edit workflows. Anything n8n can do with a Paperless credential, a hijacked Hermes can therefore do too, by building a workflow that uses that credential. The webhook secret isn't a boundary for the same reason. The real limit is what the Paperless account itself may do. With add-only permissions and ownership moved to the owner on arrival, the token can upload documents but not list, read, download, change or delete them.

### Limits and accepted risks

- A hijacked Hermes could upload junk or crafted files into Paperless. Paperless then parses them (OCR, PDF rendering), which is attack surface on VM 130. Daily image updates ([container auto-update](container-auto-update.md)) reduce this; the file type and size checks in n8n are a speed bump, not a boundary, because Hermes can edit that workflow.
- The receipt passes through VM 101's disk (Telegram download cache) and the n8n VM. If the skill lets the model look at the image, it is also sent to the model provider. The skill should forward the file without describing it unless the owner asks.
- At-least-once delivery: a retry can produce a duplicate. Paperless rejects exact duplicates by checksum, which covers the same file sent twice.
- The flow depends on Hermes and n8n both being up. If either is down the owner gets an error or no reply, not a silent loss, provided the skill reports the n8n response.

## Steps

### 0. Check that Hermes receives files (read-only, no approval)

Send a test photo and a test PDF to Hermes and check in `~/.hermes/logs/gateway.log` and the agent's tools that the gateway saves them as files the agent can read, not only as an image attached to the prompt. If it only passes images to the model, the design needs a different entry point (see [Alternatives](#alternatives)). Record the Hermes version and what was seen.

### 1. Paperless account and workflow (owner, Paperless web UI)

1. Create the user `hermes-uploader` with no superuser or staff flags and only the "Document: Add" permission. Confirm on the running version (3.6.0 when this was written) that this is enough for `post_document` and that it can't list documents (`GET /api/documents/` should return an empty list or 403).
2. Create the `receipt` tag if it doesn't exist.
3. Create a Paperless workflow: trigger "Document Added", filter on the `hermes-uploader` owner or the `receipt` tag as available, action "Assignment" setting owner to the owner's account and tag `receipt`, and removing view and change permissions for `hermes-uploader`.
4. Create an API token for `hermes-uploader` and enter it in n8n only (next step), never in Hermes or the repository.

### 2. n8n credential and workflow (owner, n8n editor)

1. Add a "Header Auth" credential `Paperless uploader` with `Authorization: Token <token>`.
2. Build the webhook workflow: Webhook node (POST, binary data on, header auth with a generated secret) → IF for type and size → HTTP Request (multipart form-data, field `document`, plus `tags` with the tag ID) to the Paperless upload URL → Respond to Webhook with the Paperless task ID or the error.
3. Don't mark this workflow "Available in MCP". This doesn't stop Hermes from finding it, but keeps it out of routine tool lists.

### 3. Network: n8n VM to Paperless (approval)

The n8n VM's Proxmox firewall rejects private ranges, but tailnet traffic is encrypted inside WireGuard, so the deciding control is the tailnet policy. First check, read-only, whether the n8n VM can already reach the Paperless port (it was enrolled untagged and owned by the owner on 2026-11-24, so it may currently share the owner's access). Then, once the n8n VM is tagged as its runbook plans, add a grant for that tag to the home-services VM's Paperless port only, with tests that deny SSH and the Uptime Kuma port. Use placeholders from ignored `config/site.json`; never put addresses or names in this repository.

### 4. Hermes skill and secret (approval for the secret)

1. Write `config/hermes/skills/receipt/SKILL.md`: trigger on `/receipt` or a file sent with the word "receipt"; post the file with `curl --form` to the webhook; report the Paperless task ID or the error; delete the local copy; never print the secret.
2. Store the webhook secret with `sudo -iu hermes hermes-secret <name>` and add it to the credential table in the [Hermes runbook](hermes-runbook.md) with how to revoke it (rotate the secret in the n8n Webhook node).
3. Seed the skill with a playbook task, as for the other skills, and restart the gateway.

### 5. Acceptance checks

1. A photo receipt and a PDF receipt sent to Hermes both appear in Paperless within a few minutes, owned by the owner, tagged `receipt`, with OCR text.
2. Using the `hermes-uploader` token, `GET /api/documents/` and `GET /api/documents/<id>/download/` for the new documents are refused or empty.
3. A non-image, non-PDF file is refused by n8n with a clear reply in Telegram.
4. Sending the same file twice gives a duplicate message, not two documents.
5. With n8n stopped, Hermes reports the failure instead of claiming success.
6. From VM 101, the Paperless port on the home-services VM is still refused.

## Alternatives

- **Upload-only drop service on VM 130.** A small service, like the Immich status server, that accepts a file on one tailnet port and writes it to Paperless's `consume` folder. No Paperless token exists anywhere, but it's another service to maintain and needs a new grant for `tag:hermes`.
- **Skip Hermes.** Paperless's mail fetcher can import receipts from a dedicated mailbox, and Paperless mobile apps can upload directly. Both are simpler and don't involve an agent; neither uses Telegram.
- **n8n's own Telegram bot.** Once the n8n Telegram relay is live, the router workflow could accept receipts directly, with no model involved. This keeps Hermes out of the path entirely.

## Open questions for the owner

- Should receipts also get a correspondent, date or amount pulled out automatically? Paperless's own matching can do this after upload without a model.
- Which entry point: Hermes (this plan), the n8n bot, or email?

# Receipts and documents from Hermes to Paperless

**Status: source artifacts prepared and read-only checks (Steps 0 & 3) verified 2026-12-14; nothing deployed or changed on live VMs yet.** Every step marked **approval** changes running infrastructure, network policy or credentials and needs the owner's explicit go-ahead under [`AGENTS.md`](../AGENTS.md).

## Prepared source artifacts (not yet deployed)

- Hermes skill & stdlib helper CLI: [`config/hermes/skills/paperless/SKILL.md`](../config/hermes/skills/paperless/SKILL.md), [`config/hermes/skills/paperless/scripts/paperless-client.py`](../config/hermes/skills/paperless/scripts/paperless-client.py)
- Hermes credential helper entry (`paperless-webhook` → `PAPERLESS_WEBHOOK_SECRET`): [`scripts/hermes/set-credentials.py`](../scripts/hermes/set-credentials.py)
- Hermes deployment playbook: [`ansible/playbooks/hermes-paperless-ingest.yml`](../ansible/playbooks/hermes-paperless-ingest.yml)
- Ready-to-import n8n workflows & import guide: [`compose/n8n/workflows/paperless-taxonomy.json`](../compose/n8n/workflows/paperless-taxonomy.json), [`compose/n8n/workflows/paperless-upload.json`](../compose/n8n/workflows/paperless-upload.json), [`compose/n8n/workflows/README.md`](../compose/n8n/workflows/README.md)
- Unit tests: [`tests/test_paperless_skill.py`](../tests/test_paperless_skill.py), [`tests/test_hermes_credentials.py`](../tests/test_hermes_credentials.py)

## Goal

The owner sends a photo or PDF (receipt, invoice, warranty or general document) to Hermes in Telegram. Hermes inspects it, proposes Paperless metadata (title, date, correspondent, document type and tags) using existing names where possible, waits for the owner to approve or tweak the proposal, then uploads it into Paperless—owned by the owner's Paperless account, with new tags and correspondents created automatically when needed.

## Why Hermes can't do this directly

Hermes has passwordless sudo, open internet and approvals off. The owner accepted that a prompt injection could take over VM 101, so Hermes is kept away from data stores:

- Its egress guard (`config/hermes/hermes-egress.nft.j2`) rejects every private address. The only exceptions are the Immich status port and n8n's HTTPS port.
- The tailnet policy gives `tag:hermes` no route to the home-services VM (130), where Paperless listens on its Tailscale address only.
- [Immich monitoring](immich-monitoring.md) set the rule: no Hermes credential for a real data store. A Paperless token that can read documents would put every receipt, invoice and tax document within reach of a hijacked agent.

## Design: Hermes → n8n → Paperless

Owner decisions confirmed 2026-12-14:
- **Propose metadata before upload:** Hermes inspects the photo/PDF, proposes `title`, `created` (date), `correspondent`, `document_type` and `tags`, and waits for the owner's confirmation or edits before uploading.
- **Auto-create tags and correspondents:** If an approved tag or correspondent does not exist in Paperless yet, n8n creates it automatically before uploading.
- **Cloud model inspection accepted:** The owner accepts sending document photos/PDFs to the configured model provider so Hermes can extract metadata.

| Piece | Where | What it does |
| --- | --- | --- |
| `paperless` skill (`config/hermes/skills/paperless`) | VM 101 | When the owner sends a photo or PDF to archive (e.g. `/paperless` or a request to file it), Hermes reads it, runs `scripts/paperless-client.py taxonomy` to fetch existing Paperless tag/correspondent/document-type names from n8n, proposes metadata in Telegram, waits for owner approval/edits, POSTs the cached file + approved metadata via `paperless-client.py upload --delete-after`, and reports the result |
| Taxonomy webhook (`compose/n8n/workflows/paperless-taxonomy.json`) | n8n VM | Checks the shared header secret (`X-Paperless-Webhook-Secret`) and returns current Paperless tag, correspondent and document-type names (no document content or IDs) so Hermes reuses existing names instead of creating near-duplicates |
| Upload webhook (`compose/n8n/workflows/paperless-upload.json`) | n8n VM | Receives the multipart upload + metadata fields, checks the shared header secret, file type (JPEG, PNG, HEIC, PDF) and size (at most 20 MB; note n8n's default `N8N_PAYLOAD_SIZE_MAX` is 16 MB), resolves tag/correspondent names case-insensitively (creating missing tags and correspondents), resolves matching document type, then forwards to Paperless |
| Paperless upload | n8n → home-services VM | `POST /api/documents/post_document/` with `document`, `title`, `created`, `correspondent`, `document_type` and `tags` (numeric IDs), using a Paperless token stored as an n8n credential |
| `hermes-uploader` Paperless account | Paperless | Can add documents, view/add tags and correspondents, and view document types—nothing else: no view, change or delete on documents, no change/delete on taxonomy, no staff or superuser |
| Paperless workflow | Paperless | On "Document Added" by `hermes-uploader`, sets the owner's account as the document owner and removes view/change permissions for `hermes-uploader`, preserving the uploaded metadata |
| Tailnet grant | Tailscale policy | The n8n VM may reach only the Paperless port on the home-services VM |

Hermes needs no new network access: it already reaches n8n's HTTPS port, and `tailscale serve` there proxies webhook paths as well as the MCP endpoint.

### Why a narrow-permission account

Hermes has all n8n MCP tools and can create or edit workflows. Anything n8n can do with a Paperless credential, a hijacked Hermes can therefore do too, by building a workflow that uses that credential. The webhook secret isn't a boundary for the same reason. The real limit is what the Paperless account itself may do. With `Document: Add` only (plus `View`/`Add` on tags and correspondents, and `View` on document types) and ownership moved to the owner on arrival, the token can upload documents and create tags/correspondents, but cannot list, read, download, change or delete any document, nor edit or delete existing tags or correspondents.

### Limits and accepted risks

- A hijacked Hermes could upload junk or crafted files into Paperless and create junk tags or correspondents. Paperless parses uploaded files (OCR, PDF rendering), which is attack surface on VM 130. Daily image updates ([container auto-update](container-auto-update.md)) reduce this; the file type and size checks in n8n are a speed bump, not a boundary, because Hermes can edit that workflow.
- Documents pass through VM 101's disk (Telegram download cache), the configured model provider (for vision/metadata extraction, accepted by the owner on 2026-12-14) and the n8n VM. The skill deletes the cached copy on VM 101 after upload.
- At-least-once delivery: a retry can produce a duplicate. Paperless rejects exact duplicates by checksum, which covers the same file sent twice.
- The flow depends on Hermes and n8n both being up. If either is down the owner gets an error or no reply, not a silent loss, provided the skill reports the n8n response.

## Steps

### 0. Check that Hermes receives files (read-only — verified 2026-12-14)

**Verified on VM 101 (`Hermes Agent v1.0.3 (2026.9.24)`, Python 3.14.9):**

- **Photos:** The Telegram adapter caches inbound photos at `~/.hermes/cache/images/img_<id>.jpg` (mode `0600`, owner `hermes`) and logs `[Telegram] Cached user photo at <path>` in `~/.hermes/logs/gateway.log`. With the current vision-capable model, `Image routing: native` attaches the image inline (`native_image_paths` in `gateway/run_inbound.py`) without injecting the cache path into the user prompt text—so the skill must locate the newly cached photo path via `~/.hermes/cache/images/` / `~/.hermes/logs/gateway.log` and keep that path across the confirmation turn.
- **PDFs / documents:** The Telegram adapter caches inbound documents at `~/.hermes/cache/documents/doc_<id>_<filename>.pdf` (owner `hermes`), logs `[Telegram] Cached user document at <path> (application/pdf)` and injects the document note into the prompt (`_prepend_inbound_document_notes`).
- Both a test photo and a test PDF were readable by the model (it extracted vendor, dates, line items and totals cleanly) and remained present on disk for `hermes` to upload.

### 1. Paperless account and workflow (owner, Paperless web UI)

1. Create the user `hermes-uploader` with no superuser or staff flags and only these permissions:
   - **Document:** Add (no View, Change or Delete)
   - **Tag:** View, Add (no Change or Delete)
   - **Correspondent:** View, Add (no Change or Delete)
   - **Document Type:** View (add `Add` only if you also want new document types auto-created; otherwise Hermes picks from existing types or leaves it blank)
2. Confirm on the running Paperless version (3.6.0 when checked) that this token can:
   - list and create a test tag/correspondent (`GET`/`POST /api/tags/`, `/api/correspondents/`),
   - list document types (`GET /api/document_types/`),
   - upload via `POST /api/documents/post_document/` with title, date, correspondent, document type and tags,
   - and **cannot** list or download documents (`GET /api/documents/` returns empty or 403).
3. Create a Paperless workflow: trigger "Document Added", filter on the `hermes-uploader` owner (or a dedicated ingestion condition), action "Assignment" setting owner to the owner's account and removing view/change permissions for `hermes-uploader`. Confirm on 3.6.0 that this assignment preserves the `title`, `created`, `correspondent`, `document_type` and `tags` sent with `post_document`.
4. Create an API token for `hermes-uploader` and enter it in n8n only (next step), never in Hermes or the repository.

### 2. n8n credentials and workflows (owner, n8n editor)

Ready-to-import templates live in [`compose/n8n/workflows/`](../compose/n8n/workflows/README.md):

1. Generate a 64-hex-character webhook secret (for example, `openssl rand -hex 32`). Keep it for Step 4 too.
2. In n8n, create two **Header Auth** credentials:
   - `Paperless uploader`: header `Authorization`, value `Token <hermes-uploader token>`
   - `Paperless webhook secret`: header `X-Paperless-Webhook-Secret`, value `<generated secret>`
3. Import `compose/n8n/workflows/paperless-taxonomy.json`: replace `REPLACE_HOME_SERVICES_TAILSCALE_IP` in **Set Paperless URL** with the `home-services` Tailscale IP, bind the two credentials, confirm **Available in MCP** is off, save and activate.
4. Import `compose/n8n/workflows/paperless-upload.json`: replace `REPLACE_HOME_SERVICES_TAILSCALE_IP` in **Validate Request**, bind the two credentials on the Webhook and HTTP Request nodes, confirm **Available in MCP** is off, save and activate.

### 3. Network: n8n VM to Paperless (read-only checked 2026-12-14; tagging/grant needs approval)

**Read-only findings (2026-12-14):**
- On VM 140 (`n8n`), `tailscale status --json --self --peers=false` reports `Tags: None` (still untagged, owned by the owner).
- From inside the running `n8n-n8n-1` container (n8n `3.6.2`), `fetch("http://<home-services-tailscale-ip>:8000/api/")` returned **HTTP 200**—so n8n workflows can already reach Paperless over Tailscale with no Docker networking changes.
- Because VM 140 is untagged, the VM host also reaches Uptime Kuma (3001 → 302) and SSH (22) on `home-services`.
- From VM 101 (`hermes`), `curl http://<home-services-tailscale-ip>:8000/api/` was immediately refused (`curl (7) ... after 0 ms`), confirming Hermes remains isolated from Paperless.

**Remaining hardening (owner Tailscale console, approval):** tag VM 140 (for example, `tag:n8n`) as planned in [compose/n8n/README.md](../compose/n8n/README.md), add a tailnet grant allowing only `tag:n8n` → `home-services` TCP `8000` (Paperless), and verify that SSH (22) and Uptime Kuma (3001) are refused from VM 140 while Paperless (8000) still returns 200.

### 4. Hermes skill and secret (approval for live deploy & secret)

1. Dry-run and apply [`ansible/playbooks/hermes-paperless-ingest.yml`](../ansible/playbooks/hermes-paperless-ingest.yml) (`--check --diff` first, then apply after approval). This updates `/usr/local/bin/hermes-secret`, writes `/etc/homelab/paperless-webhook-base-url`, seeds `~/.hermes/skills/productivity/paperless/SKILL.md` and `scripts/paperless-client.py`, and pins `/paperless` in the Telegram menu.
2. On VM 101, store the webhook secret interactively: `sudo -iu hermes hermes-secret paperless-webhook` (paste the same secret from Step 2).
3. Restart `hermes-gateway`: `sudo -iu hermes bash -c 'export XDG_RUNTIME_DIR=/run/user/$(id -u); systemctl --user restart hermes-gateway'`.

### 5. Acceptance checks

1. A photo and a PDF sent to Hermes each trigger a clear metadata proposal in Telegram and do not upload until the owner confirms.
2. After confirmation, both appear in Paperless within a few minutes, owned by the owner, with the approved title, date, correspondent, document type, tags and OCR text.
3. Approving a brand-new tag and correspondent creates them in Paperless automatically; a second upload using the same names reuses them without duplicates.
4. Using the `hermes-uploader` token, `GET /api/documents/` and `GET /api/documents/<id>/download/` for the new documents are refused or empty, and `DELETE` on a tag/correspondent is refused.
5. A non-image, non-PDF file is refused by n8n with a clear reply in Telegram.
6. Sending the same file twice gives a duplicate message, not two documents.
7. With n8n stopped, Hermes reports the failure instead of claiming success.
8. From VM 101, the Paperless port on the home-services VM is still refused.

## Alternatives

- **Upload-only drop service on VM 130.** A small service, like the Immich status server, that accepts a file on one tailnet port and writes it to Paperless's `consume` folder. No Paperless token exists anywhere, but it can't pass per-document tags/metadata cleanly and needs a new grant for `tag:hermes`.
- **Skip Hermes.** Paperless's mail fetcher can import receipts from a dedicated mailbox, and Paperless mobile apps can upload directly. Both are simpler and don't involve an agent; neither uses Telegram or interactive metadata proposals.
- **n8n's own Telegram bot.** Once the n8n Telegram relay is live, the router workflow could accept receipts directly. Keeping it in Hermes avoids splitting chat across bots and reuses Hermes's vision model for metadata proposals.

## Open questions for the owner

- Should `Document Type` also auto-create new types, or stay restricted to existing Paperless document types (default: existing only)?

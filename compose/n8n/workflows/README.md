# Paperless ingestion workflows for Hermes

Ready-to-import n8n workflow templates for [Receipts and documents from Hermes to Paperless](../../../docs/hermes-paperless-receipts.md). Both use only built-in n8n nodes (no community packages, no shell/file nodes, no `$env` access) and keep `availableInMCP: false`.

## Credentials to create in n8n (Settings / Credentials)

1. **Header Auth** named `Paperless uploader`:
   - **Name:** `Authorization`
   - **Value:** `Token <hermes-uploader API token from Paperless>`
2. **Header Auth** named `Paperless webhook secret`:
   - **Name:** `X-Paperless-Webhook-Secret`
   - **Value:** `<generated 64-hex-char secret>` (for example, `openssl rand -hex 32`) — enter this same secret on VM 101 via `sudo -iu hermes hermes-secret paperless-webhook`

## Import and configure

1. In n8n, create a workflow → **...** → **Import from File** → select `paperless-taxonomy.json`.
   - Open **Set Paperless URL** and replace `REPLACE_HOME_SERVICES_TAILSCALE_IP` with the `home-services` Tailscale IP from ignored site inventory.
   - Rebind **Webhook** to `Paperless webhook secret` and **Get Tags / Get Correspondents / Get Document Types** to `Paperless uploader`.
   - Keep **Available in MCP** off, save, and **Publish / Activate**.
2. Import `paperless-upload.json` the same way.
   - Open **Validate Request** and replace `REPLACE_HOME_SERVICES_TAILSCALE_IP` on line 1 with the `home-services` Tailscale IP.
   - Rebind **Webhook** to `Paperless webhook secret`, and rebind **Get Tags / Get Correspondents / Get Document Types / Create Correspondent / Create Tag / Upload to Paperless** to `Paperless uploader`.
   - Keep **Available in MCP** off, save, and **Publish / Activate**.

Note: n8n's default `N8N_PAYLOAD_SIZE_MAX` is 16 MB. Photos and PDFs up to 16 MB upload without changing `compose/n8n/compose.yml`.

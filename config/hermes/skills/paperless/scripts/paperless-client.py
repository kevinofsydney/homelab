#!/usr/bin/env python3
"""Helper CLI for the Hermes /paperless skill.

Reads the webhook base URL from /etc/homelab/paperless-webhook-base-url and
PAPERLESS_WEBHOOK_SECRET from ~/.hermes/.env. Never prints the secret.
"""
import argparse
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import sys
import time
import urllib.error
import urllib.request

DEFAULT_ENV_PATH = Path.home() / ".hermes" / ".env"
DEFAULT_BASE_URL_PATH = Path("/etc/homelab/paperless-webhook-base-url")
DEFAULT_CACHE_ROOT = Path.home() / ".hermes" / "cache"
SECRET_HEADER = "X-Paperless-Webhook-Secret"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
ALLOWED_EXTENSIONS = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".pdf": "application/pdf",
}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def read_secret(env_path: Path = DEFAULT_ENV_PATH) -> str:
    """Return PAPERLESS_WEBHOOK_SECRET from the Hermes dotenv file."""
    if not env_path.is_file():
        raise ValueError(f"Credentials file not found: {env_path}")
    text = env_path.read_text(encoding="utf-8")
    match = re.search(r"^\s*(?:export\s+)?PAPERLESS_WEBHOOK_SECRET=[\"']?([^\"'\r\n]+)", text, re.M)
    if not match:
        raise ValueError("PAPERLESS_WEBHOOK_SECRET is not set in ~/.hermes/.env")
    secret = match.group(1).strip()
    if not secret:
        raise ValueError("PAPERLESS_WEBHOOK_SECRET is empty")
    return secret


def read_base_url(base_url_path: Path = DEFAULT_BASE_URL_PATH) -> str:
    """Return the configured n8n webhook base URL (no trailing slash)."""
    if not base_url_path.is_file():
        raise ValueError(f"Webhook base URL file not found: {base_url_path}")
    url = base_url_path.read_text(encoding="utf-8").strip().rstrip("/")
    if not re.match(r"^https?://[A-Za-z0-9._:-]+(?:/[A-Za-z0-9._~/-]*)?$", url):
        raise ValueError("Configured webhook base URL is invalid")
    return url


def redact(text: str, secret: str) -> str:
    """Ensure the shared webhook secret never appears in output or error messages."""
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def is_within_cache(path: Path, cache_root: Path = DEFAULT_CACHE_ROOT) -> bool:
    """True only when *path* is a regular non-symlink file inside cache/images or cache/documents."""
    if path.is_symlink() or not path.is_file():
        return False
    resolved = path.resolve()
    for sub in ("images", "documents"):
        allowed_dir = (cache_root / sub).resolve()
        try:
            resolved.relative_to(allowed_dir)
            return True
        except ValueError:
            continue
    return False


def find_latest_cached(
    kind: str = "any",
    limit: int = 5,
    max_age_minutes: float = 120.0,
    cache_root: Path = DEFAULT_CACHE_ROOT,
) -> list[dict]:
    """List recently cached Telegram photos and/or documents, newest first."""
    subdirs = []
    if kind in ("any", "image"):
        subdirs.append(("image", cache_root / "images"))
    if kind in ("any", "document"):
        subdirs.append(("document", cache_root / "documents"))

    now = time.time()
    cutoff = now - (max_age_minutes * 60.0) if max_age_minutes > 0 else 0.0
    entries = []
    for entry_kind, directory in subdirs:
        if not directory.is_dir() or directory.is_symlink():
            continue
        for item in directory.iterdir():
            if item.is_symlink() or not item.is_file():
                continue
            ext = item.suffix.lower()
            if ext not in ALLOWED_EXTENSIONS:
                continue
            stat_result = item.stat()
            if stat_result.st_mtime < cutoff:
                continue
            entries.append(
                {
                    "path": str(item.resolve()),
                    "kind": entry_kind,
                    "name": item.name,
                    "mime_type": ALLOWED_EXTENSIONS[ext],
                    "size_bytes": stat_result.st_size,
                    "age_seconds": max(0, int(now - stat_result.st_mtime)),
                    "_mtime": stat_result.st_mtime,
                }
            )
    entries.sort(key=lambda item: item["_mtime"], reverse=True)
    result = []
    for entry in entries[: max(1, limit)]:
        entry.pop("_mtime", None)
        result.append(entry)
    return result


def build_multipart_body(
    fields: list[tuple[str, str]],
    file_field: str,
    filename: str,
    mime_type: str,
    file_bytes: bytes,
) -> tuple[bytes, str]:
    """Encode an RFC 7578 multipart/form-data payload using stdlib only."""
    boundary = f"----HermesPaperless{secrets.token_hex(16)}"
    safe_filename = re.sub(r'[\r\n"\\]', "_", filename) or "upload.bin"
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}\r\n".encode("ascii"))
    chunks.append(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{safe_filename}"\r\n'.encode("utf-8")
    )
    chunks.append(f"Content-Type: {mime_type}\r\n\r\n".encode("ascii"))
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def fetch_taxonomy(base_url: str, secret: str, timeout: int = 30) -> dict:
    """Fetch current Paperless tag, correspondent and document type names via n8n."""
    url = f"{base_url}/paperless-taxonomy"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            SECRET_HEADER: secret,
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(redact(f"Taxonomy request failed with HTTP {exc.code}: {body}", secret)) from None
    except urllib.error.URLError as exc:
        raise RuntimeError(redact(f"Could not reach n8n taxonomy webhook: {exc.reason}", secret)) from None
    except json.JSONDecodeError:
        raise RuntimeError("Taxonomy webhook returned invalid JSON") from None


def upload_document(
    *,
    base_url: str,
    secret: str,
    file_path: Path,
    title: str,
    created: str | None = None,
    correspondent: str | None = None,
    document_type: str | None = None,
    tags: list[str] | None = None,
    delete_after: bool = False,
    cache_root: Path = DEFAULT_CACHE_ROOT,
    timeout: int = 60,
) -> dict:
    """Upload a photo or PDF with approved metadata to the n8n Paperless upload webhook."""
    if file_path.is_symlink():
        raise ValueError("Refusing symlinked upload path")
    if not file_path.is_file():
        raise ValueError(f"File not found: {file_path}")
    ext = file_path.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported file extension '{ext or '(none)'}'; allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}")
    size = file_path.stat().st_size
    if size <= 0:
        raise ValueError("Refusing to upload an empty file")
    if size > MAX_UPLOAD_BYTES:
        raise ValueError(f"File is {size} bytes, exceeding the {MAX_UPLOAD_BYTES} byte limit")

    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Title must not be empty")
    if created is not None:
        created = created.strip()
        if created and not DATE_RE.match(created):
            raise ValueError("created must be formatted as YYYY-MM-DD")

    clean_tags: list[str] = []
    seen_lower: set[str] = set()
    for tag in tags or []:
        t = tag.strip()
        if t and t.lower() not in seen_lower:
            seen_lower.add(t.lower())
            clean_tags.append(t)

    fields: list[tuple[str, str]] = [("title", clean_title)]
    if created:
        fields.append(("created", created))
    if correspondent and correspondent.strip():
        fields.append(("correspondent", correspondent.strip()))
    if document_type and document_type.strip():
        fields.append(("document_type", document_type.strip()))
    if clean_tags:
        fields.append(("tags", json.dumps(clean_tags)))

    mime_type = ALLOWED_EXTENSIONS.get(ext) or mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    body, content_type = build_multipart_body(
        fields=fields,
        file_field="document",
        filename=file_path.name,
        mime_type=mime_type,
        file_bytes=file_path.read_bytes(),
    )

    url = f"{base_url}/paperless-upload"
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            SECRET_HEADER: secret,
            "Content-Type": content_type,
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw.strip() else {"ok": True}
            except json.JSONDecodeError:
                payload = {"ok": True, "raw": raw[:400]}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(redact(f"Upload failed with HTTP {exc.code}: {err_body}", secret)) from None
    except urllib.error.URLError as exc:
        raise RuntimeError(redact(f"Could not reach n8n upload webhook: {exc.reason}", secret)) from None

    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError(redact(f"Upload rejected by n8n: {payload.get('error', payload)}", secret))

    deleted = False
    if delete_after:
        if is_within_cache(file_path, cache_root=cache_root):
            file_path.unlink()
            deleted = True
    if isinstance(payload, dict):
        payload["local_cache_deleted"] = deleted
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hermes helper for Paperless ingestion via n8n.")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_PATH)
    parser.add_argument("--base-url-file", type=Path, default=DEFAULT_BASE_URL_PATH)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--cache-root", type=Path, default=DEFAULT_CACHE_ROOT)

    sub = parser.add_subparsers(dest="command", required=True)

    p_find = sub.add_parser("find-latest", help="List recently cached Telegram images and documents.")
    p_find.add_argument("--kind", choices=["any", "image", "document"], default="any")
    p_find.add_argument("--limit", type=int, default=5)
    p_find.add_argument("--max-age-minutes", type=float, default=120.0)

    sub.add_parser("taxonomy", help="Fetch existing Paperless tags, correspondents and document types.")

    p_up = sub.add_parser("upload", help="Upload a cached photo or PDF to Paperless via n8n.")
    p_up.add_argument("--file", required=True, type=Path)
    p_up.add_argument("--title", required=True)
    p_up.add_argument("--created", default=None)
    p_up.add_argument("--correspondent", default=None)
    p_up.add_argument("--document-type", default=None)
    p_up.add_argument("--tag", action="append", default=[])
    p_up.add_argument("--delete-after", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "find-latest":
            print(
                json.dumps(
                    find_latest_cached(
                        kind=args.kind,
                        limit=args.limit,
                        max_age_minutes=args.max_age_minutes,
                        cache_root=args.cache_root,
                    ),
                    indent=2,
                )
            )
            return 0

        base_url = args.base_url.strip().rstrip("/") if args.base_url else read_base_url(args.base_url_file)
        secret = read_secret(args.env_file)

        if args.command == "taxonomy":
            print(json.dumps(fetch_taxonomy(base_url, secret), indent=2))
            return 0

        if args.command == "upload":
            result = upload_document(
                base_url=base_url,
                secret=secret,
                file_path=args.file,
                title=args.title,
                created=args.created,
                correspondent=args.correspondent,
                document_type=args.document_type,
                tags=args.tag,
                delete_after=args.delete_after,
                cache_root=args.cache_root,
            )
            print(json.dumps(result, indent=2))
            return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

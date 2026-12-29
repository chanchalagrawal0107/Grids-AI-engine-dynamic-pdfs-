"""Tenant-scoped file storage under DATA_DIR, plus HMAC-signed URLs for page images.

ponytail: local disk; the same paths map onto S3 keys when the deployment needs object storage.
"""
import hashlib
import hmac
import os
import secrets
import shutil
import time
from pathlib import Path


class Storage:
    def __init__(self, data_dir: Path):
        self.root = data_dir
        self._secret = self._load_secret()

    def _load_secret(self) -> bytes:
        env = os.environ.get("URL_SIGNING_SECRET")
        if env:
            return env.encode()
        path = self.root / ".signing_key"  # generated once per data dir, never committed (data/ is git-ignored)
        if not path.exists():
            self.root.mkdir(parents=True, exist_ok=True)
            path.write_text(secrets.token_hex(32))
        return path.read_text().strip().encode()

    def doc_dir(self, tenant_id: str, document_id: str) -> Path:
        return self.root / "tenants" / tenant_id / "documents" / document_id

    def source_pdf(self, tenant_id: str, document_id: str) -> Path:
        return self.doc_dir(tenant_id, document_id) / "source.pdf"

    def page_image(self, tenant_id: str, document_id: str, page_no: int, size: str) -> Path:
        return self.doc_dir(tenant_id, document_id) / "pages" / f"{page_no:04d}-{size}.png"

    def section_image(self, tenant_id: str, document_id: str, section_id: str) -> Path:
        return self.doc_dir(tenant_id, document_id) / "sections" / f"{section_id}.png"

    def audio_file(self, tenant_id: str, asset_id: str, fmt: str) -> Path:
        return self.root / "tenants" / tenant_id / "audio" / f"{asset_id}.{fmt}"

    def media_dir(self, tenant_id: str, document_id: str, media_id: str) -> Path:
        return self.doc_dir(tenant_id, document_id) / "media" / media_id

    def delete_document(self, tenant_id: str, document_id: str) -> None:
        shutil.rmtree(self.doc_dir(tenant_id, document_id), ignore_errors=True)

    # ------------------------------------------------------------------ signed image URLs (<img> cannot send auth headers)

    def sign(self, tenant_id: str, document_id: str, ttl_s: int = 6 * 3600) -> dict:
        # Expiry snapped to the next whole hour: the same link for up to an hour, so browsers can cache images and lists compare equal.
        exp = (int(time.time()) + ttl_s) // 3600 * 3600 + 3600
        return {"exp": exp, "sig": self._mac(tenant_id, document_id, exp)}

    def verify(self, tenant_id: str, document_id: str, exp: int, sig: str) -> bool:
        return exp >= time.time() and hmac.compare_digest(self._mac(tenant_id, document_id, exp), sig)

    def _mac(self, tenant_id: str, document_id: str, exp: int) -> str:
        return hmac.new(self._secret, f"{tenant_id}:{document_id}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]

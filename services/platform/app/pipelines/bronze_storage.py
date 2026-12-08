from dataclasses import dataclass
import hashlib
import io
from pathlib import Path
from typing import BinaryIO, Optional

from azure.core.exceptions import ResourceExistsError
from azure.storage.blob import BlobServiceClient
from sqlalchemy import text

from app.core.config import settings


@dataclass(frozen=True)
class UploadResult:
    blob_path: str
    sha256_hash: str
    file_size_bytes: int
    status: str  # landed | duplicate_skipped | processed
    skipped: bool = False


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total = 0
    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
            total += len(chunk)
    return hasher.hexdigest(), total


class BronzeStorageClient:
    """Azurite Blob Storage client for SHA-256 deduplicated Bronze raw object landing."""

    def __init__(
        self,
        connection_string: Optional[str] = None,
        container_name: Optional[str] = None,
        blob_service_client: Optional[BlobServiceClient] = None,
    ) -> None:
        self.connection_string = connection_string or settings.azurite_connection_string
        self.container_name = container_name or settings.azurite_container
        self.client = blob_service_client or BlobServiceClient.from_connection_string(
            self.connection_string
        )

    def ensure_container(self):
        container = self.client.get_container_client(self.container_name)
        try:
            container.create_container()
        except ResourceExistsError:
            pass
        return container

    @staticmethod
    def find_by_sha256(db_engine, sha256_hash: str) -> Optional[str]:
        if db_engine is None:
            return None
        with db_engine.connect() as conn:
            row = conn.execute(
                text("SELECT blob_path FROM bronze.blob_manifest WHERE sha256_hash = :sha"),
                {"sha": sha256_hash},
            ).fetchone()
            return row[0] if row else None

    @staticmethod
    def record_manifest(
        db_engine,
        blob_path: str,
        sha256_hash: str,
        dataset: str,
        file_size_bytes: int,
        status: str = "landed",
    ) -> None:
        if db_engine is None:
            return
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO bronze.blob_manifest (
                        blob_path, sha256_hash, dataset, file_size_bytes, status, uploaded_at
                    )
                    VALUES (:blob_path, :sha256_hash, :dataset, :file_size_bytes, :status, now())
                    ON CONFLICT (blob_path) DO UPDATE SET
                        sha256_hash = EXCLUDED.sha256_hash,
                        dataset = EXCLUDED.dataset,
                        file_size_bytes = EXCLUDED.file_size_bytes,
                        status = EXCLUDED.status,
                        uploaded_at = now()
                    """
                ),
                {
                    "blob_path": blob_path,
                    "sha256_hash": sha256_hash,
                    "dataset": dataset,
                    "file_size_bytes": file_size_bytes,
                    "status": status,
                },
            )

    @staticmethod
    def update_manifest_status(
        db_engine,
        blob_path: str,
        status: str,
        rows_in: int = 0,
        rows_quarantined: int = 0,
    ) -> None:
        if db_engine is None:
            return
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE bronze.blob_manifest
                    SET status = :status,
                        rows_in = :rows_in,
                        rows_quarantined = :rows_quarantined,
                        processed_at = CASE WHEN :status = 'processed' THEN now() ELSE processed_at END
                    WHERE blob_path = :blob_path
                    """
                ),
                {
                    "blob_path": blob_path,
                    "status": status,
                    "rows_in": rows_in,
                    "rows_quarantined": rows_quarantined,
                },
            )

    def _has_matching_blob_sha(self, blob_path: str, sha256_hash: str) -> bool:
        """Fallback blob-metadata dedup check when no DB manifest is passed."""
        container = self.ensure_container()
        blob_client = container.get_blob_client(blob_path)
        try:
            props = blob_client.get_blob_properties()
            meta = getattr(props, "metadata", None) or {}
            return meta.get("sha256") == sha256_hash
        except Exception:
            return False

    def upload_bytes(
        self,
        data: bytes,
        blob_path: str,
        dataset: str,
        db_engine=None,
    ) -> UploadResult:
        sha256_hash = compute_sha256_bytes(data)
        file_size_bytes = len(data)

        existing = self.find_by_sha256(db_engine, sha256_hash)
        if existing is not None or (db_engine is None and self._has_matching_blob_sha(blob_path, sha256_hash)):
            return UploadResult(
                blob_path=existing or blob_path,
                sha256_hash=sha256_hash,
                file_size_bytes=file_size_bytes,
                status="duplicate_skipped",
                skipped=True,
            )

        container = self.ensure_container()
        blob_client = container.get_blob_client(blob_path)
        blob_client.upload_blob(
            data,
            overwrite=True,
            metadata={"sha256": sha256_hash, "dataset": dataset},
        )
        self.record_manifest(
            db_engine,
            blob_path=blob_path,
            sha256_hash=sha256_hash,
            dataset=dataset,
            file_size_bytes=file_size_bytes,
            status="landed",
        )
        return UploadResult(
            blob_path=blob_path,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size_bytes,
            status="landed",
            skipped=False,
        )

    def upload_raw_file(
        self,
        local_path: Path,
        blob_path: str,
        dataset: str,
        db_engine=None,
    ) -> UploadResult:
        sha256_hash, file_size_bytes = compute_sha256_file(local_path)

        existing = self.find_by_sha256(db_engine, sha256_hash)
        if existing is not None or (db_engine is None and self._has_matching_blob_sha(blob_path, sha256_hash)):
            return UploadResult(
                blob_path=existing or blob_path,
                sha256_hash=sha256_hash,
                file_size_bytes=file_size_bytes,
                status="duplicate_skipped",
                skipped=True,
            )

        container = self.ensure_container()
        blob_client = container.get_blob_client(blob_path)
        with local_path.open("rb") as f:
            blob_client.upload_blob(
                f,
                overwrite=True,
                metadata={"sha256": sha256_hash, "dataset": dataset},
            )
        self.record_manifest(
            db_engine,
            blob_path=blob_path,
            sha256_hash=sha256_hash,
            dataset=dataset,
            file_size_bytes=file_size_bytes,
            status="landed",
        )
        return UploadResult(
            blob_path=blob_path,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size_bytes,
            status="landed",
            skipped=False,
        )

    def stream_blob_bytes(self, blob_path: str) -> bytes:
        container = self.ensure_container()
        blob_client = container.get_blob_client(blob_path)
        return blob_client.download_blob().readall()

    def open_blob_stream(self, blob_path: str) -> BinaryIO:
        return io.BytesIO(self.stream_blob_bytes(blob_path))

    def list_blobs(self, name_starts_with: str = "raw/") -> list[dict]:
        container = self.ensure_container()
        items = []
        for blob in container.list_blobs(name_starts_with=name_starts_with, include=["metadata"]):
            items.append(
                {
                    "name": blob.name,
                    "size": blob.size,
                    "metadata": getattr(blob, "metadata", None) or {},
                }
            )
        return items

"""메타데이터 버전 조회와 선택 버전 복원(design 10.3).

복원은 서버 상태를 되감는 것이 아니라 정방향 쓰기다.

1. 선택한 버전 N을 내려받아 복호화한다(blob 모드는 ``GET /sync/metadata?version=N``,
   records 모드는 ``GET /sync/metadata/records/snapshot?version=N``).
2. 각 파일 레코드를 로컬과 비교해 다르면 N의 내용을 쓰고 레코드 version을 올려
   pending으로 표시한다. 로컬에 있고 N에 없는(또는 N에서 삭제된) 경로는 tombstone
   (pending)으로 만든다. version을 올려야 다른 기기의 충돌 해결이 복원 결과를 최신으로
   받아들인다.
3. 현재 버전을 base로 CAS 업로드한다(``SyncClient.upload_metadata``).

물리 청크가 이미 지워진 파일은 복원해도 내용이 없을 수 있어, 복원 뒤 로컬 청크 존재를
확인해 누락 목록을 돌려준다.
"""

from __future__ import annotations

import base64
import dataclasses
import logging
from dataclasses import dataclass, field

import httpx

from stardustlib.exceptions import SyncError
from stardustlib.models import FileMetadata

logger = logging.getLogger(__name__)

_TIMEOUT = 30.0


class VersionNotRetainedError(SyncError):
    """요청한 버전이 정리되어(410) 복원할 수 없다."""


@dataclass
class RestoreReport:
    """복원 결과."""

    version: int
    restored: list[str] = field(default_factory=list)
    tombstoned: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # 로컬 청크/블록이 없는 경로
    uploaded: bool = False  # 서버로 전파까지 끝났는지(pending 없음)


async def fetch_versions(auth_client) -> dict:
    """``GET /sync/metadata/versions`` 응답(mode, current_version, versions...)."""
    token = await auth_client.get_valid_token()
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.get(
            f"{auth_client.server_url}/sync/metadata/versions",
            headers={"Authorization": f"Bearer {token}"},
        )
    if resp.status_code == 404:
        raise SyncError("서버가 버전 조회를 지원하지 않습니다(서버 업데이트 필요)")
    if resp.status_code >= 400:
        raise SyncError(f"버전 목록 조회 실패: HTTP {resp.status_code}")
    return resp.json()


async def _fetch_snapshot(
    sync_client, mode: str, version: int
) -> dict[str, tuple[FileMetadata, list | None]]:
    """버전 N의 {virtual_path: (레코드, 청크 매니페스트)}."""
    auth = sync_client._auth_client
    token = await auth.get_valid_token()
    headers = {"Authorization": f"Bearer {token}"}
    base = auth.server_url
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        if mode == "records":
            resp = await client.get(
                f"{base}/sync/metadata/records/snapshot",
                params={"version": version}, headers=headers,
            )
        else:
            resp = await client.get(
                f"{base}/sync/metadata", params={"version": version},
                headers=headers,
            )
    if resp.status_code == 410:
        raise VersionNotRetainedError(f"버전 {version} 은 정리되어 복원할 수 없습니다")
    if resp.status_code == 404:
        raise SyncError(f"버전 {version} 을 찾을 수 없습니다")
    if resp.status_code >= 400:
        raise SyncError(f"버전 {version} 조회 실패: HTTP {resp.status_code}")

    if mode != "records":
        records, chunks = sync_client._read_blob_snapshot(resp.content)
        return {
            r.virtual_path: (r, chunks.get(r.virtual_path, []) if chunks is not None else None)
            for r in records
        }

    from stardustlib.metadata_records import (
        deserialize_chunks,
        deserialize_metadata,
        unpad_plaintext,
    )

    snapshot: dict[str, tuple[FileMetadata, list | None]] = {}
    for item in resp.json().get("records", []):
        encrypted = base64.b64decode(item["encrypted_record"])
        plaintext = unpad_plaintext(sync_client._decrypt_blob(encrypted))
        rec = deserialize_metadata(plaintext)
        snapshot[rec.virtual_path] = (rec, deserialize_chunks(plaintext))
    return snapshot


def _chunk_key(chunks: list | None) -> list:
    return [
        (c.index, c.chunk_ref, c.source_id, c.hash) for c in (chunks or [])
    ]


def _same(local: FileMetadata, local_chunks: list, rec: FileMetadata,
          chunks: list | None) -> bool:
    """로컬 레코드가 스냅샷 레코드와 내용상 같은지(version·sync_status 제외)."""
    return (
        local.deleted == rec.deleted
        and local.source_id == rec.source_id
        and local.physical_path == rec.physical_path
        and local.file_size == rec.file_size
        and local.modified_at == rec.modified_at
        and (chunks is None or _chunk_key(local_chunks) == _chunk_key(chunks))
    )


def _apply_snapshot(
    sync_client, snapshot: dict[str, tuple[FileMetadata, list | None]],
    report: RestoreReport,
) -> None:
    """스냅샷을 로컬에 반영한다(version을 올리고 pending 표시)."""
    store = sync_client._metadata_store
    for path, (rec, chunks) in snapshot.items():
        local = store.lookup_any(path)
        if local is None:
            if rec.deleted:
                continue
        elif _same(local, store.get_chunks(path), rec, chunks):
            continue
        elif rec.deleted:
            if not local.deleted:
                store.delete(path)  # tombstone(version+1, pending)
                report.tombstoned.append(path)
            continue
        next_version = max(local.version if local else 0, rec.version) + 1
        restored = dataclasses.replace(rec, version=next_version)
        sync_client._insert_from_server(restored, chunks)
        store.set_sync_status(path, "pending")
        report.restored.append(path)

    conn = store._get_conn()
    live = [
        row["virtual_path"]
        for row in conn.execute("SELECT virtual_path FROM files WHERE deleted = 0")
    ]
    for path in live:
        if path not in snapshot:
            store.delete(path)
            report.tombstoned.append(path)


def _find_missing(sync_client, paths: list[str]) -> list[str]:
    """복원한 파일 중 로컬 소스에 물리 청크/블록이 없는 경로(원격 청크는 확인하지 않는다)."""
    pool = sync_client._storage_pool
    if pool is None:
        return []
    store = sync_client._metadata_store
    missing: list[str] = []
    for path in paths:
        rec = store.lookup(path)
        if rec is None:
            continue
        chunks = store.get_chunks(path)
        refs = (
            [(c.source_id, c.chunk_ref) for c in chunks if not _is_remote(pool, c)]
            if chunks else [(rec.source_id, rec.physical_path)]
        )
        for source_id, physical in refs:
            source = pool._get_source_by_id(source_id)
            if source is None or getattr(source, "is_remote", False):
                continue
            try:
                if not source.exists(physical):
                    missing.append(path)
                    break
            except OSError:
                missing.append(path)
                break
    return missing


def _is_remote(pool, chunk) -> bool:
    source = pool._get_source_by_id(chunk.source_id)
    return source is None or getattr(source, "is_remote", False)


async def restore_version(sync_client, version: int) -> RestoreReport:
    """서버의 메타데이터 버전 N을 새 버전으로 되살린다(정방향 쓰기).

    Raises:
        VersionNotRetainedError: 버전이 정리됨(410).
        SyncError: 조회 실패, 키 불일치 상태 등.
    """
    if sync_client.key_mismatch:
        raise SyncError("키 불일치 상태에서는 복원할 수 없습니다")
    info = await fetch_versions(sync_client._auth_client)
    mode = info.get("mode", "blob")
    snapshot = await _fetch_snapshot(sync_client, mode, version)

    report = RestoreReport(version=version)
    _apply_snapshot(sync_client, snapshot, report)
    report.missing = _find_missing(sync_client, report.restored)

    await sync_client.upload_metadata()
    report.uploaded = not sync_client._metadata_store.get_pending_files()
    if not report.uploaded:
        logger.warning(
            "복원 내용을 서버에 전파하지 못했습니다(충돌/네트워크). "
            "다시 실행하거나 daemon 동기화를 기다리세요"
        )
    return report

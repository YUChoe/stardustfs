"""SQLCipher 기반 메타데이터 저장소.

pysqlcipher3가 사용 가능하면 암호화된 SQLite를 사용하고,
사용 불가능하면 표준 sqlite3로 폴백한다 (개발/테스트 환경용).

멀티스레드 환경(cheroot)에서 안전하게 동작하도록
스레드 로컬 연결과 WAL 모드를 사용한다.
"""

import logging
import shutil
import threading
import time
from typing import Any

from stardustlib.models import ChunkRef, EntryInfo, FileMetadata

logger = logging.getLogger(__name__)

# pysqlcipher3 임포트 시도, 실패 시 표준 sqlite3 폴백
try:
    from pysqlcipher3 import dbapi2 as sqlite3_module

    _ENCRYPTION_AVAILABLE = True
except ImportError:
    import sqlite3 as sqlite3_module  # type: ignore[no-redef]

    _ENCRYPTION_AVAILABLE = False
    logger.warning(
        "pysqlcipher3를 사용할 수 없습니다. "
        "암호화 없이 표준 sqlite3를 사용합니다."
    )

_CONNECTION_TIMEOUT = 10  # 초


_SCHEMA_SQL = """\
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    virtual_path TEXT NOT NULL UNIQUE,
    source_id TEXT NOT NULL,
    physical_path TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    modified_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_files_virtual_path ON files(virtual_path);
CREATE INDEX IF NOT EXISTS idx_files_source_id ON files(source_id);

CREATE TABLE IF NOT EXISTS directories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    virtual_path TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_directories_virtual_path ON directories(virtual_path);
"""

# 청크 네이티브 저장(chunked=1) 파일의 청크 카피 위치. 청크 하나가 여러 위치에
# 놓이므로 위치마다 1행이다(카피 수 = 위치 수). 레거시 통짜 blob(chunked=0)은 이
# 테이블에 행이 없고 files의 source_id/physical_path가 정본이다.
#
# device_id는 PK에 들어가므로 NULL을 쓸 수 없다. 빈 문자열이 "이 기기(레거시 로컬)"를
# 뜻하고, 조회 시 None으로 되돌려 기존 호출부의 판정(None=로컬)을 유지한다.
_FILE_CHUNKS_SQL = """\
CREATE TABLE IF NOT EXISTS file_chunks (
    virtual_path  TEXT    NOT NULL,
    chunk_index   INTEGER NOT NULL,
    device_id     TEXT    NOT NULL DEFAULT '',
    source_id     TEXT    NOT NULL,
    chunk_ref     TEXT,
    kind          TEXT    NOT NULL DEFAULT 'source',
    size          INTEGER NOT NULL,
    hash          TEXT,
    PRIMARY KEY (virtual_path, chunk_index, device_id, source_id)
);
CREATE INDEX IF NOT EXISTS idx_file_chunks_source ON file_chunks(source_id);
CREATE INDEX IF NOT EXISTS idx_file_chunks_path
    ON file_chunks(virtual_path, chunk_index);
"""

# 타 사용자 청크 보관 인덱스(ParityStore). 청크 바이트는 스토리지 소스에 놓이고
# 인가(owner_user_id)와 쿼터 회계(SUM(size))는 여기서 SQL로 처리한다.
_HOSTED_CHUNKS_SQL = """\
CREATE TABLE IF NOT EXISTS hosted_chunks (
    chunk_id       TEXT NOT NULL PRIMARY KEY,
    owner_user_id  TEXT NOT NULL,
    source_id      TEXT NOT NULL,
    physical_path  TEXT NOT NULL,
    size           INTEGER NOT NULL,
    stored_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hosted_chunks_owner
    ON hosted_chunks(owner_user_id);
"""


class MetadataStore:
    """SQLCipher 기반 암호화 메타데이터 저장소.

    멀티스레드 환경에서 안전하게 동작하도록 스레드 로컬 연결을 사용한다.
    WAL 모드로 읽기/쓰기 동시성을 향상시킨다.
    """

    def __init__(self, db_path: str, encryption_key: bytes) -> None:
        self._db_path = db_path
        self._encryption_key = encryption_key
        self._local = threading.local()
        self._lock = threading.Lock()
        self._initialized = False

    def _get_conn(self) -> Any:
        """현재 스레드의 DB 연결을 반환한다. 없으면 새로 생성."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3_module.connect(
                self._db_path, timeout=_CONNECTION_TIMEOUT,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3_module.Row
            if _ENCRYPTION_AVAILABLE:
                key_hex = self._encryption_key.hex()
                conn.execute(f"PRAGMA key = \"x'{key_hex}'\"")
            # WAL 모드: 읽기/쓰기 동시성 향상
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            self._local.conn = conn
        return conn

    @property
    def _conn(self) -> Any:
        """하위 호환성을 위한 프로퍼티."""
        return self._get_conn()

    def initialize(self) -> None:
        """데이터베이스 스키마를 생성한다."""
        conn = self._get_conn()
        conn.executescript(_SCHEMA_SQL)
        conn.commit()
        self._migrate_to_v2()
        self._migrate_to_v3()
        self._migrate_to_v4()
        self._migrate_to_v5()
        self._migrate_to_v6()
        self._migrate_to_v7()
        self._migrate_to_v8()
        self._initialized = True
        logger.info("Metadata Store 초기화 완료: %s", self._db_path)

    def _needs_migration(self) -> bool:
        """v2 마이그레이션이 필요한지 판단한다.

        schema_version 테이블이 존재하고 version >= 2이면 불필요.
        files 테이블에 version 컬럼이 없으면 필요.
        """
        conn = self._get_conn()

        # schema_version 테이블 존재 여부 확인
        cursor = conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name='schema_version'"
        )
        if cursor.fetchone() is not None:
            row = conn.execute(
                "SELECT version FROM schema_version WHERE id = 1"
            ).fetchone()
            if row is not None and row["version"] >= 2:
                return False

        # files 테이블에 version 컬럼 존재 여부 확인
        cursor = conn.execute("PRAGMA table_info(files)")
        columns = [row["name"] for row in cursor.fetchall()]
        if "version" in columns:
            return False

        return True

    def _migrate_to_v2(self) -> None:
        """v1 → v2 스키마 마이그레이션을 수행한다.

        - DB 파일 백업 ("{원본}.v1.bak")
        - files 테이블에 version, device_id, sync_status 컬럼 추가
        - schema_version 테이블 생성 및 버전 기록
        - 기존 레코드 초기값 설정
        - 실패 시 트랜잭션 롤백
        """
        if not self._needs_migration():
            return

        # DB 파일 백업
        backup_path = f"{self._db_path}.v1.bak"
        try:
            shutil.copy2(self._db_path, backup_path)
            logger.info("DB 백업 생성: %s", backup_path)
        except OSError as e:
            logger.error("DB 백업 실패, 마이그레이션 중단: %s", e)
            return

        conn = self._get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")

            # files 테이블에 컬럼 추가
            conn.execute(
                "ALTER TABLE files ADD COLUMN version INTEGER NOT NULL DEFAULT 1"
            )
            conn.execute(
                "ALTER TABLE files ADD COLUMN device_id TEXT"
            )
            conn.execute(
                "ALTER TABLE files ADD COLUMN sync_status TEXT DEFAULT 'synced'"
            )

            # 기존 레코드 초기값 설정
            conn.execute(
                "UPDATE files SET version = 1, sync_status = 'synced' "
                "WHERE version = 1"
            )

            # schema_version 테이블 생성 및 버전 기록
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version ("
                "    id INTEGER PRIMARY KEY CHECK (id = 1),"
                "    version INTEGER NOT NULL,"
                "    migrated_at REAL NOT NULL"
                ")"
            )
            conn.execute(
                "INSERT OR REPLACE INTO schema_version (id, version, migrated_at) "
                "VALUES (1, 2, ?)",
                (time.time(),),
            )

            conn.commit()
            logger.info("MetadataStore v2 스키마 마이그레이션 완료")
        except Exception as e:
            conn.rollback()
            logger.error("스키마 마이그레이션 실패, 롤백 수행: %s", e)
            raise

    def _migrate_to_v3(self) -> None:
        """v2 → v3 스키마 마이그레이션을 수행한다.

        - files 테이블에 deleted 컬럼 추가 (tombstone, 삭제 동기화용)
        - schema_version을 3으로 갱신
        이미 deleted 컬럼이 존재하면 아무 작업도 하지 않는다.
        """
        conn = self._get_conn()

        cursor = conn.execute("PRAGMA table_info(files)")
        columns = [row["name"] for row in cursor.fetchall()]
        if "deleted" in columns:
            return

        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "ALTER TABLE files ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0"
            )
            conn.execute(
                "INSERT OR REPLACE INTO schema_version (id, version, migrated_at) "
                "VALUES (1, 3, ?)",
                (time.time(),),
            )
            conn.commit()
            logger.info("MetadataStore v3 스키마 마이그레이션 완료 (tombstone)")
        except Exception as e:
            conn.rollback()
            logger.error("v3 스키마 마이그레이션 실패, 롤백 수행: %s", e)
            raise

    def _migrate_to_v4(self) -> None:
        """v3 → v4 스키마 마이그레이션을 수행한다.

        - files 테이블에 replication_status 컬럼 추가 (none|pending|replicated)
        - schema_version을 4로 갱신
        이미 컬럼이 존재하면 아무 작업도 하지 않는다. 기존 레코드는 DEFAULT 'none'.
        """
        conn = self._get_conn()

        cursor = conn.execute("PRAGMA table_info(files)")
        columns = [row["name"] for row in cursor.fetchall()]
        if "replication_status" in columns:
            return

        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "ALTER TABLE files ADD COLUMN replication_status "
                "TEXT NOT NULL DEFAULT 'none'"
            )
            conn.execute(
                "INSERT OR REPLACE INTO schema_version (id, version, migrated_at) "
                "VALUES (1, 4, ?)",
                (time.time(),),
            )
            conn.commit()
            logger.info(
                "MetadataStore v4 스키마 마이그레이션 완료 (replication_status)"
            )
        except Exception as e:
            conn.rollback()
            logger.error("v4 스키마 마이그레이션 실패, 롤백 수행: %s", e)
            raise

    def _migrate_to_v5(self) -> None:
        """v4 → v5: files에 evicted 컬럼 추가 (로컬 원본 축출=복제본 전용 표시).

        이미 컬럼이 있으면 아무 작업도 하지 않는다. 기존 레코드는 DEFAULT 0.
        """
        conn = self._get_conn()
        cursor = conn.execute("PRAGMA table_info(files)")
        columns = [row["name"] for row in cursor.fetchall()]
        if "evicted" in columns:
            return
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "ALTER TABLE files ADD COLUMN evicted INTEGER NOT NULL DEFAULT 0"
            )
            conn.execute(
                "INSERT OR REPLACE INTO schema_version (id, version, migrated_at) "
                "VALUES (1, 5, ?)",
                (time.time(),),
            )
            conn.commit()
            logger.info("MetadataStore v5 스키마 마이그레이션 완료 (evicted)")
        except Exception as e:
            conn.rollback()
            logger.error("v5 스키마 마이그레이션 실패, 롤백 수행: %s", e)
            raise

    def _migrate_to_v6(self) -> None:
        """v5 → v6: replication_status 전파 백필(일회성).

        replication_status는 과거 비-버전 로컬 컬럼이라, 동기화 전파 도입(version 증가
        방식) 이전에 replicated가 된 파일은 다른 디바이스로 상태가 전파되지 않았다.
        이 마이그레이션은 status가 none이 아닌 활성 파일의 version을 한 번 올리고
        sync_status='pending'으로 표시해, 소유자가 다음 동기화에서 status를 재업로드하게
        한다(수신 측은 머지에서 version과 함께 채택). 한 번만 수행한다(schema_version=6).
        replication_status 값 자체는 바꾸지 않는다.
        """
        conn = self._get_conn()
        cur = conn.execute("PRAGMA table_info(files)")
        cols = [r["name"] for r in cur.fetchall()]
        if "replication_status" not in cols:
            return  # v4 이전(있을 수 없음) — 안전 가드
        row = conn.execute(
            "SELECT version FROM schema_version WHERE id = 1"
        ).fetchone()
        if row is not None and row["version"] >= 6:
            return  # 이미 백필됨
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE files SET version = version + 1, sync_status = 'pending' "
                "WHERE deleted = 0 AND COALESCE(replication_status, 'none') != 'none'"
            )
            conn.execute(
                "INSERT OR REPLACE INTO schema_version (id, version, migrated_at) "
                "VALUES (1, 6, ?)",
                (time.time(),),
            )
            conn.commit()
            logger.info(
                "MetadataStore v6 마이그레이션 완료 (replication_status 전파 백필)"
            )
        except Exception as e:
            conn.rollback()
            logger.error("v6 마이그레이션 실패, 롤백 수행: %s", e)
            raise

    def _migrate_to_v7(self) -> None:
        """v6 → v7: 청크 네이티브 저장 스키마.

        - file_chunks 테이블 생성(파일별 청크 배치)
        - files에 chunked 컬럼 추가(0=레거시 통짜 blob, 1=청크 표현)
        - schema_version을 7로 갱신

        기존 파일은 chunked=0이 되어 기존 단일 blob 경로로 계속 읽힌다.
        멱등하다: 컬럼/테이블이 이미 있으면 해당 단계를 건너뛴다.
        """
        conn = self._get_conn()
        cur = conn.execute("PRAGMA table_info(files)")
        cols = [r["name"] for r in cur.fetchall()]
        has_chunked = "chunked" in cols
        row = conn.execute(
            "SELECT version FROM schema_version WHERE id = 1"
        ).fetchone()
        if has_chunked and row is not None and row["version"] >= 7:
            return
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.executescript(_FILE_CHUNKS_SQL)
            if not has_chunked:
                conn.execute(
                    "ALTER TABLE files ADD COLUMN chunked "
                    "INTEGER NOT NULL DEFAULT 0"
                )
            conn.execute(
                "INSERT OR REPLACE INTO schema_version (id, version, migrated_at) "
                "VALUES (1, 7, ?)",
                (time.time(),),
            )
            conn.commit()
            logger.info(
                "MetadataStore v7 스키마 마이그레이션 완료 (file_chunks, chunked)"
            )
        except Exception as e:
            conn.rollback()
            logger.error("v7 스키마 마이그레이션 실패, 롤백 수행: %s", e)
            raise

    def _migrate_to_v8(self) -> None:
        """v7 → v8: 청크 카피 위치 다중화 + 타 사용자 청크 보관 인덱스.

        - file_chunks PK를 `(virtual_path, chunk_index, device_id, source_id)`로
          바꿔 청크 하나가 여러 위치를 갖게 한다. 기존 행은 위치 1개로 이관되고
          NULL device_id는 빈 문자열(이 기기)로 채운다.
        - hosted_chunks 테이블 추가(ParityStore의 index.json 대체).

        PK 변경은 ALTER로 불가하므로 테이블을 새로 만들어 복사한 뒤 교체한다.
        진행 전 DB를 `.v7.bak`으로 복사하고, 실패하면 백업 경로를 로그에 남기고
        예외를 올린다(반쯤 바뀐 스키마로 기동하지 않는다).
        """
        conn = self._get_conn()
        cur = conn.execute("PRAGMA table_info(file_chunks)")
        cols = {r["name"] for r in cur.fetchall()}
        if not cols:
            return  # v7 미수행(있을 수 없음) — 안전 가드
        row = conn.execute(
            "SELECT version FROM schema_version WHERE id = 1"
        ).fetchone()
        if "kind" in cols and row is not None and row["version"] >= 8:
            return

        backup_path = f"{self._db_path}.v7.bak"
        if "kind" not in cols:
            # 실제 데이터 이관이 필요한 경우에만 백업한다(빈 스키마 갱신은 제외).
            try:
                conn.execute("PRAGMA wal_checkpoint(FULL)")
                shutil.copy2(self._db_path, backup_path)
                logger.info("DB 백업 생성: %s", backup_path)
            except OSError as e:
                logger.error(
                    "v8 마이그레이션 중단 — DB 백업 실패(%s): %s", backup_path, e
                )
                raise
        try:
            conn.execute("BEGIN IMMEDIATE")
            if "kind" not in cols:
                conn.execute("""
                    CREATE TABLE file_chunks_v8 (
                        virtual_path  TEXT    NOT NULL,
                        chunk_index   INTEGER NOT NULL,
                        device_id     TEXT    NOT NULL DEFAULT '',
                        source_id     TEXT    NOT NULL,
                        chunk_ref     TEXT,
                        kind          TEXT    NOT NULL DEFAULT 'source',
                        size          INTEGER NOT NULL,
                        hash          TEXT,
                        PRIMARY KEY (virtual_path, chunk_index, device_id, source_id)
                    )
                """)
                conn.execute(
                    "INSERT OR IGNORE INTO file_chunks_v8 "
                    "(virtual_path, chunk_index, device_id, source_id, "
                    "chunk_ref, kind, size, hash) "
                    "SELECT virtual_path, chunk_index, COALESCE(device_id, ''), "
                    "source_id, chunk_ref, 'source', size, hash "
                    "FROM file_chunks"
                )
                conn.execute("DROP TABLE file_chunks")
                conn.execute(
                    "ALTER TABLE file_chunks_v8 RENAME TO file_chunks"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_file_chunks_source "
                    "ON file_chunks(source_id)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_file_chunks_path "
                    "ON file_chunks(virtual_path, chunk_index)"
                )
            # executescript는 열린 트랜잭션을 커밋해 버리므로 문장 단위로 실행한다.
            for stmt in _HOSTED_CHUNKS_SQL.split(";"):
                if stmt.strip():
                    conn.execute(stmt)
            conn.execute(
                "INSERT OR REPLACE INTO schema_version (id, version, migrated_at) "
                "VALUES (1, 8, ?)",
                (time.time(),),
            )
            conn.commit()
            logger.info(
                "MetadataStore v8 스키마 마이그레이션 완료 "
                "(청크 카피 위치 다중화, hosted_chunks)"
            )
        except Exception as e:
            conn.rollback()
            logger.error(
                "v8 마이그레이션 실패, 롤백 수행 — 백업: %s: %s", backup_path, e
            )
            raise

    # --- 청크 매니페스트 CRUD ---

    def put_chunks(self, virtual_path: str, chunks: list) -> None:
        """파일의 청크 매니페스트를 통째로 교체하고 chunked=1로 표시한다.

        기존 행을 지우고 새로 넣는다. 호출자가 이미 트랜잭션을 열어둔 경우(write 경로)
        그 트랜잭션에 편입되어 청크 기록과 메타데이터 커밋이 함께 성립한다.

        Args:
            virtual_path: 가상 파일 경로.
            chunks: ChunkRef 목록(chunk_index 중복 불가).
        """
        conn = self._get_conn()
        conn.execute(
            "DELETE FROM file_chunks WHERE virtual_path = ?", (virtual_path,)
        )
        conn.executemany(
            "INSERT INTO file_chunks "
            "(virtual_path, chunk_index, chunk_ref, source_id, device_id, "
            "kind, size, hash) VALUES (?, ?, ?, ?, ?, 'source', ?, ?)",
            [
                (
                    virtual_path, c.index, c.chunk_ref, c.source_id,
                    c.device_id or "", c.size, c.hash,
                )
                for c in chunks
            ],
        )
        conn.execute(
            "UPDATE files SET chunked = 1 WHERE virtual_path = ?",
            (virtual_path,),
        )

    def get_chunks(self, virtual_path: str) -> list:
        """파일의 청크 매니페스트를 chunk_index 순으로 반환한다(없으면 빈 목록).

        청크당 카피가 여럿이어도 매니페스트 한 줄(먼저 등록된 위치)만 돌려준다 —
        파일 크기·삭제·이관 등 기존 호출부는 청크당 위치 1개를 기대한다. 위치 전체가
        필요하면 `get_chunk_locations`를 쓴다.
        """
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT chunk_index, chunk_ref, source_id, device_id, size, hash, "
            "MIN(rowid) AS first_row "
            "FROM file_chunks WHERE virtual_path = ? "
            "GROUP BY chunk_index ORDER BY chunk_index",
            (virtual_path,),
        )
        return [
            ChunkRef(
                index=row["chunk_index"],
                chunk_ref=row["chunk_ref"],
                source_id=row["source_id"],
                device_id=row["device_id"] or None,
                size=row["size"],
                hash=row["hash"],
            )
            for row in cursor.fetchall()
        ]

    def get_chunk_locations(self, virtual_path: str) -> dict:
        """청크 index → 이 기기가 아는 카피 위치 목록.

        카피 간 우열이 없으므로 순서는 등록 순(rowid)일 뿐 우선순위가 아니다. 읽기
        우선순위(로컬 우선)는 호출자가 자기 device_id로 정한다.
        """
        from stardustlib.chunk_location import ChunkLocation

        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT chunk_index, device_id, source_id, chunk_ref, kind "
            "FROM file_chunks WHERE virtual_path = ? "
            "ORDER BY chunk_index, rowid",
            (virtual_path,),
        )
        out: dict[int, list] = {}
        for row in cursor.fetchall():
            out.setdefault(row["chunk_index"], []).append(
                ChunkLocation(
                    device_id=row["device_id"] or "",
                    source_id=row["source_id"],
                    chunk_ref=row["chunk_ref"],
                    kind=row["kind"] or "source",
                )
            )
        return out

    def add_chunk_location(
        self, virtual_path: str, chunk_index: int, location,
        size: int, chunk_hash: str | None = None,
    ) -> None:
        """카피 위치를 추가한다(같은 위치 재등록은 멱등).

        청크 자체 정보(size/hash)는 위치와 무관하게 같으므로 그대로 함께 넣는다.
        """
        conn = self._get_conn()
        conn.execute(
            "INSERT OR REPLACE INTO file_chunks "
            "(virtual_path, chunk_index, device_id, source_id, chunk_ref, "
            "kind, size, hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                virtual_path, chunk_index, location.device_id or "",
                location.source_id, location.chunk_ref, location.kind,
                size, chunk_hash,
            ),
        )
        conn.commit()

    def remove_chunk_location(
        self, virtual_path: str, chunk_index: int, device_id: str,
        source_id: str,
    ) -> None:
        """카피 위치를 제거한다(이전 완료 후 원래 카피를 지울 때).

        마지막 위치까지 지우면 청크를 잃으므로, 호출자가 새 위치 등록을 먼저 마쳐야
        한다(Property 5).
        """
        conn = self._get_conn()
        conn.execute(
            "DELETE FROM file_chunks WHERE virtual_path = ? AND chunk_index = ? "
            "AND device_id = ? AND source_id = ?",
            (virtual_path, chunk_index, device_id or "", source_id),
        )
        conn.commit()

    def delete_chunks(self, virtual_path: str) -> None:
        """파일의 청크 매니페스트를 삭제하고 chunked=0으로 되돌린다."""
        conn = self._get_conn()
        conn.execute(
            "DELETE FROM file_chunks WHERE virtual_path = ?", (virtual_path,)
        )
        conn.execute(
            "UPDATE files SET chunked = 0 WHERE virtual_path = ?",
            (virtual_path,),
        )

    def update_chunk_location(
        self,
        virtual_path: str,
        chunk_index: int,
        source_id: str,
        device_id: str | None,
        chunk_ref: str | None = None,
        from_device_id: str | None = None,
        from_source_id: str | None = None,
    ) -> None:
        """청크 카피 하나를 다른 위치로 옮긴 사실을 기록한다.

        스필오버·evacuate·축출처럼 카피가 자리를 옮기는 경우에 쓴다(카피 수는 그대로).
        옮길 카피를 from_device_id/from_source_id로 지목할 수 있고, 지목하지 않으면
        매니페스트 위치(먼저 등록된 행)를 옮긴다.

        목적지에 이미 다른 행이 있으면 그 행을 지운 뒤 옮긴다 — 같은 위치에 카피를
        두 번 두지 않기 위해서다(Property 2).
        """
        conn = self._get_conn()
        if from_source_id is not None:
            row = conn.execute(
                "SELECT rowid FROM file_chunks WHERE virtual_path = ? "
                "AND chunk_index = ? AND device_id = ? AND source_id = ?",
                (
                    virtual_path, chunk_index, (from_device_id or ""),
                    from_source_id,
                ),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT MIN(rowid) AS rowid FROM file_chunks "
                "WHERE virtual_path = ? AND chunk_index = ?",
                (virtual_path, chunk_index),
            ).fetchone()
        if row is None or row["rowid"] is None:
            return  # 옮길 카피가 없다(이미 지워졌거나 다른 표현)
        target_rowid = row["rowid"]
        # 목적지 중복 행 제거(PK 충돌 방지 + 같은 소스 2카피 금지)
        conn.execute(
            "DELETE FROM file_chunks WHERE virtual_path = ? AND chunk_index = ? "
            "AND device_id = ? AND source_id = ? AND rowid != ?",
            (
                virtual_path, chunk_index, (device_id or ""), source_id,
                target_rowid,
            ),
        )
        if chunk_ref is None:
            conn.execute(
                "UPDATE file_chunks SET source_id = ?, device_id = ? "
                "WHERE rowid = ?",
                (source_id, device_id or "", target_rowid),
            )
        else:
            conn.execute(
                "UPDATE file_chunks SET source_id = ?, device_id = ?, "
                "chunk_ref = ? WHERE rowid = ?",
                (source_id, device_id or "", chunk_ref, target_rowid),
            )
        conn.commit()

    # --- 타 사용자 청크 보관 인덱스(ParityStore) ---

    def put_hosted_chunk(
        self, chunk_id: str, owner_user_id: str, source_id: str,
        physical_path: str, size: int,
    ) -> None:
        """보관한 타 사용자 청크를 인덱싱한다(같은 chunk_id 재보관은 교체)."""
        conn = self._get_conn()
        conn.execute(
            "INSERT OR REPLACE INTO hosted_chunks "
            "(chunk_id, owner_user_id, source_id, physical_path, size, stored_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                chunk_id, owner_user_id, source_id, physical_path, size,
                time.time(),
            ),
        )
        conn.commit()

    def get_hosted_chunk(self, chunk_id: str) -> dict | None:
        """보관 청크의 소유자·위치를 반환한다(없으면 None)."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT chunk_id, owner_user_id, source_id, physical_path, size "
            "FROM hosted_chunks WHERE chunk_id = ?",
            (chunk_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "chunk_id": row["chunk_id"],
            "owner_user_id": row["owner_user_id"],
            "source_id": row["source_id"],
            "physical_path": row["physical_path"],
            "size": row["size"],
        }

    def delete_hosted_chunk(self, chunk_id: str) -> None:
        """보관 청크 인덱스를 제거한다(멱등)."""
        conn = self._get_conn()
        conn.execute(
            "DELETE FROM hosted_chunks WHERE chunk_id = ?", (chunk_id,)
        )
        conn.commit()

    def hosted_bytes(self) -> int:
        """보관 중인 타 사용자 청크의 합계 바이트(쿼터 회계)."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT COALESCE(SUM(size), 0) AS total FROM hosted_chunks"
        ).fetchone()
        return int(row["total"]) if row else 0

    def list_hosted_chunks(self) -> list[dict]:
        """보관 청크 전체 목록(진단·이관용)."""
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT chunk_id, owner_user_id, source_id, physical_path, size "
            "FROM hosted_chunks ORDER BY stored_at"
        )
        return [
            {
                "chunk_id": row["chunk_id"],
                "owner_user_id": row["owner_user_id"],
                "source_id": row["source_id"],
                "physical_path": row["physical_path"],
                "size": row["size"],
            }
            for row in cursor.fetchall()
        ]

    def list_chunked_paths_in_source(self, source_id: str) -> list:
        """해당 소스에 청크를 하나라도 둔 활성 파일의 가상 경로 목록을 반환한다.

        청크 파일은 files.source_id가 첫 청크 기준이라, 그 값만 보면 다른 소스에
        첫 청크가 있는 파일의 청크를 놓친다. evacuate/detach가 소스에 남은 청크를
        빠뜨리지 않도록 file_chunks를 직접 조회한다.
        """
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT DISTINCT c.virtual_path FROM file_chunks c "
            "JOIN files f ON f.virtual_path = c.virtual_path "
            "WHERE c.source_id = ? AND f.deleted = 0",
            (source_id,),
        )
        return [row["virtual_path"] for row in cursor.fetchall()]

    def live_chunk_paths_for_device(
        self, device_id: str
    ) -> set:
        """활성 파일이 참조하는 (source_id, chunk_ref) 집합을 반환한다(orphan GC용).

        삭제되지 않은(deleted=0) 파일의 청크 중 현재 디바이스 소유(device_id 일치)
        이거나 소유자 미지정(NULL)인 것만 모은다. 이 집합의 청크 파일은 GC 대상에서
        제외한다.
        """
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT c.source_id, c.chunk_ref FROM file_chunks c "
            "JOIN files f ON f.virtual_path = c.virtual_path "
            "WHERE f.deleted = 0 AND c.device_id IN (?, '')",
            (device_id,),
        )
        return {
            (row["source_id"], row["chunk_ref"])
            for row in cursor.fetchall()
        }

    # --- 파일 메타데이터 CRUD ---

    _VALID_SYNC_STATUSES = ("synced", "pending", "conflict")
    _VALID_REPLICATION_STATUSES = ("none", "pending", "replicated")
    def insert(
        self,
        virtual_path: str,
        source_id: str,
        physical_path: str,
        file_size: int,
        created_at: float,
        modified_at: float,
        device_id: str | None = None,
    ) -> None:
        """파일 메타데이터를 삽입한다.

        version=1, sync_status="pending"으로 초기 삽입한다.
        device_id는 이 변경을 수행한 디바이스 ID (없으면 NULL).
        동일 경로에 tombstone(삭제 마커)이 남아 있으면 재활성화한다.
        """
        conn = self._get_conn()
        # 동일 경로에 tombstone이 있으면 재활성화 (version 증가로 삭제보다 우선)
        existing = conn.execute(
            "SELECT version FROM files WHERE virtual_path = ?",
            (virtual_path,),
        ).fetchone()
        if existing is not None:
            conn.execute(
                "UPDATE files SET source_id = ?, physical_path = ?, "
                "file_size = ?, created_at = ?, modified_at = ?, "
                "version = version + 1, sync_status = 'pending', deleted = 0, "
                "device_id = ? "
                "WHERE virtual_path = ?",
                (source_id, physical_path, file_size, created_at, modified_at,
                 device_id, virtual_path),
            )
            conn.commit()
            return
        conn.execute(
            "INSERT INTO files "
            "(virtual_path, source_id, physical_path, file_size, "
            "created_at, modified_at, version, sync_status, deleted, device_id) "
            "VALUES (?, ?, ?, ?, ?, ?, 1, 'pending', 0, ?)",
            (virtual_path, source_id, physical_path, file_size, created_at,
             modified_at, device_id),
        )
        conn.commit()

    def update(
        self,
        virtual_path: str,
        file_size: int,
        modified_at: float,
        device_id: str | None = None,
        source_id: str | None = None,
        physical_path: str | None = None,
    ) -> None:
        """파일 메타데이터를 갱신한다.

        version을 1 증가시키고 sync_status를 "pending"으로 설정한다.
        device_id는 이 변경을 수행한 디바이스 ID (없으면 기존 값 유지).
        source_id/physical_path는 소유권 이전(takeover) 시 물리 위치를 함께
        갱신하기 위해 사용한다 (없으면 기존 값 유지).

        내용이 바뀌었으므로 replication_status를 'none'으로 무효화한다. 청크 ID는
        경로 기반이라 홀더가 옛 내용을 그대로 들고 있어도 건강해 보이므로, 여기서
        무효화하지 않으면 수정된 파일이 자동 백업 대상('none'|'pending')에서 영구히
        제외되어 낡은 백업이 '완료'로 남는다.
        """
        conn = self._get_conn()
        set_clauses = [
            "file_size = ?",
            "modified_at = ?",
            "version = version + 1",
            "sync_status = 'pending'",
            "evicted = 0",  # 내용/위치 갱신 = 재구체화 → 축출 플래그 해제
            "replication_status = 'none'",  # 내용 변경 → 기존 복제본은 무효
        ]
        params: list = [file_size, modified_at]
        if device_id is not None:
            set_clauses.append("device_id = ?")
            params.append(device_id)
        if source_id is not None:
            set_clauses.append("source_id = ?")
            params.append(source_id)
        if physical_path is not None:
            set_clauses.append("physical_path = ?")
            params.append(physical_path)
        params.append(virtual_path)
        conn.execute(
            f"UPDATE files SET {', '.join(set_clauses)} WHERE virtual_path = ?",
            tuple(params),
        )
        conn.commit()

    def increment_version(self, virtual_path: str, device_id: str) -> None:
        """파일의 version을 1 증가시키고 device_id를 설정한다."""
        conn = self._get_conn()
        conn.execute(
            "UPDATE files SET version = version + 1, device_id = ? "
            "WHERE virtual_path = ?",
            (device_id, virtual_path),
        )
        conn.commit()

    def set_sync_status(self, virtual_path: str, status: str) -> None:
        """sync_status를 변경한다.

        Args:
            virtual_path: 대상 파일의 가상 경로.
            status: 유효값 "synced", "pending", "conflict".

        Raises:
            ValueError: 유효하지 않은 status 값.
        """
        if status not in self._VALID_SYNC_STATUSES:
            raise ValueError(
                f"유효하지 않은 sync_status: {status!r}. "
                f"허용값: {self._VALID_SYNC_STATUSES}"
            )
        conn = self._get_conn()
        conn.execute(
            "UPDATE files SET sync_status = ? WHERE virtual_path = ?",
            (status, virtual_path),
        )
        conn.commit()

    def mark_synced(self, virtual_path: str, version: int) -> None:
        """업로드를 마친 레코드를 synced로 바꾼다. 업로드 중에 바뀐 레코드는 그대로 둔다.

        무조건 synced로 바꾸면 업로드하는 동안 바뀐 백업 상태 등이 전파되지 않는다.
        """
        conn = self._get_conn()
        conn.execute(
            "UPDATE files SET sync_status = 'synced' "
            "WHERE virtual_path = ? AND version = ?",
            (virtual_path, version),
        )
        conn.commit()

    def set_replication_status(self, virtual_path: str, status: str) -> None:
        """replication_status를 변경한다 (none|pending|replicated).

        Raises:
            ValueError: 유효하지 않은 status 값.
        """
        if status not in self._VALID_REPLICATION_STATUSES:
            raise ValueError(
                f"유효하지 않은 replication_status: {status!r}. "
                f"허용값: {self._VALID_REPLICATION_STATUSES}"
            )
        conn = self._get_conn()
        row = conn.execute(
            "SELECT replication_status FROM files WHERE virtual_path = ?",
            (virtual_path,),
        ).fetchone()
        if row is None:
            return  # 레코드 없음
        if (row["replication_status"] or "none") == status:
            return  # 변경 없음 → no-op(version churn 방지)
        # 값이 바뀌면 version 증가 + pending → 동기화로 다른 디바이스에 전파.
        # replication_status는 소유자가 설정하는 전역 파일 속성으로, 모든 디바이스가
        # 동일한 백업 상태를 보도록 한다. 수신 측은 머지에서 version과 함께 채택한다.
        conn.execute(
            "UPDATE files SET replication_status = ?, version = version + 1, "
            "sync_status = 'pending' WHERE virtual_path = ?",
            (status, virtual_path),
        )
        conn.commit()

    def get_replication_status(self, virtual_path: str) -> str | None:
        """파일의 replication_status를 반환한다(레코드 없으면 None)."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT replication_status FROM files WHERE virtual_path = ?",
            (virtual_path,),
        ).fetchone()
        return row["replication_status"] if row is not None else None

    def mark_evicted(self, virtual_path: str) -> None:
        """로컬 원본 축출(복제본 전용)로 표시한다. evicted는 디바이스-로컬 상태로
        version/sync_status를 바꾸지 않는다(동기화로 전파되지 않음)."""
        conn = self._get_conn()
        conn.execute(
            "UPDATE files SET evicted = 1 WHERE virtual_path = ?",
            (virtual_path,),
        )
        conn.commit()

    def list_eviction_candidates(self) -> list[FileMetadata]:
        """축출 후보(replicated·미축출·활성)를 오래된 순(modified_at ASC)으로 반환한다.

        로컬 소유 여부는 호출자(storage_pool)가 소스로 필터한다.
        """
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT virtual_path, source_id, physical_path, file_size, "
            "created_at, modified_at, version, device_id, sync_status, deleted, "
            "evicted FROM files WHERE deleted = 0 AND evicted = 0 "
            "AND replication_status = 'replicated' ORDER BY modified_at ASC",
        )
        return [self._row_to_metadata(row) for row in cursor.fetchall()]

    @staticmethod
    def _row_to_metadata(row) -> FileMetadata:
        """files 행을 FileMetadata로 변환한다(evicted/replication_status는 키 없으면 기본)."""
        keys = row.keys()
        return FileMetadata(
            virtual_path=row["virtual_path"],
            source_id=row["source_id"],
            physical_path=row["physical_path"],
            file_size=row["file_size"],
            created_at=row["created_at"],
            modified_at=row["modified_at"],
            version=row["version"],
            device_id=row["device_id"],
            sync_status=row["sync_status"],
            deleted=bool(row["deleted"]),
            evicted=bool(row["evicted"]) if "evicted" in keys else False,
            replication_status=(
                row["replication_status"] if "replication_status" in keys
                else "none"
            ),
        )

    def list_files_in_source(self, source_id: str) -> list[FileMetadata]:
        """해당 소스에 저장된 활성(deleted=0) 파일 목록을 반환한다(evacuate 대상)."""
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT virtual_path, source_id, physical_path, file_size, "
            "created_at, modified_at, version, device_id, sync_status, deleted "
            "FROM files WHERE source_id = ? AND deleted = 0",
            (source_id,),
        )
        return [
            FileMetadata(
                virtual_path=row["virtual_path"], source_id=row["source_id"],
                physical_path=row["physical_path"], file_size=row["file_size"],
                created_at=row["created_at"], modified_at=row["modified_at"],
                version=row["version"], device_id=row["device_id"],
                sync_status=row["sync_status"], deleted=bool(row["deleted"]),
            )
            for row in cursor.fetchall()
        ]

    def list_virtual_paths_for_replication(
        self, statuses: tuple[str, ...], owner_device_id: str | None = None
    ) -> list[str]:
        """리플리케이션 대상 가상 경로 목록을 반환한다(자동 백업/heal용).

        deleted=0 이고 replication_status가 statuses 중 하나인 파일. owner_device_id가
        주어지면 그 device 소유(또는 레거시 NULL=로컬)만 포함한다 — 다른 device가
        소유한 원격 파일은 그 device가 백업하므로 제외한다.
        """
        if not statuses:
            return []
        conn = self._get_conn()
        placeholders = ",".join("?" for _ in statuses)
        sql = (
            "SELECT virtual_path FROM files "
            "WHERE deleted = 0 AND COALESCE(replication_status, 'none') "
            f"IN ({placeholders})"
        )
        params: list = list(statuses)
        if owner_device_id is not None:
            sql += " AND (device_id = ? OR device_id IS NULL)"
            params.append(owner_device_id)
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [row["virtual_path"] for row in rows]

    def list_paths_with_local_chunks(
        self, statuses: tuple[str, ...], device_id: str
    ) -> list[str]:
        """이 device에 청크가 하나라도 있는 파일 경로를 반환한다(자동 백업용).

        소유는 사용자 단위이고 device는 보관 위치이므로, 백업 대상은 파일 레코드를
        관리하는 기기(`files.device_id`)가 아니라 물리 청크를 실제로 들고 있는
        기기가 정한다. 그래야 데이터가 없는 기기가 원본을 릴레이로 당겨오는 왕복이
        생기지 않는다.

        `file_chunks.device_id`가 NULL이면 로컬 보관이므로 포함한다. 청크 레코드가
        없는 파일은 제외한다 — 올릴 물리 데이터가 이 기기에 없다.
        """
        if not statuses:
            return []
        conn = self._get_conn()
        placeholders = ",".join("?" for _ in statuses)
        rows = conn.execute(
            "SELECT DISTINCT f.virtual_path FROM files f "
            "JOIN file_chunks c ON c.virtual_path = f.virtual_path "
            "WHERE f.deleted = 0 "
            f"AND COALESCE(f.replication_status, 'none') IN ({placeholders}) "
            "AND c.device_id IN (?, '')",
            (*statuses, device_id),
        ).fetchall()
        return [row["virtual_path"] for row in rows]

    def get_pending_files(self) -> list[FileMetadata]:
        """sync_status가 "pending"인 모든 파일 목록을 반환한다.

        tombstone(deleted=1)도 pending이면 포함한다 (삭제 동기화 업로드 대상).
        """
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT virtual_path, source_id, physical_path, file_size, "
            "created_at, modified_at, version, device_id, sync_status, deleted, "
            "COALESCE(replication_status, 'none') AS replication_status "
            "FROM files WHERE sync_status = 'pending'"
        )
        results: list[FileMetadata] = []
        for row in cursor.fetchall():
            results.append(FileMetadata(
                virtual_path=row["virtual_path"],
                source_id=row["source_id"],
                physical_path=row["physical_path"],
                file_size=row["file_size"],
                created_at=row["created_at"],
                modified_at=row["modified_at"],
                version=row["version"],
                device_id=row["device_id"],
                sync_status=row["sync_status"],
                deleted=bool(row["deleted"]),
                # 빠뜨리면 다른 기기에 항상 'none'으로 전파된다.
                replication_status=row["replication_status"],
            ))
        return results

    def delete(self, virtual_path: str) -> None:
        """파일을 tombstone으로 표시한다 (soft delete).

        실제 행을 제거하지 않고 deleted=1, version+1, sync_status='pending'으로
        설정하여 삭제 사실이 다른 디바이스로 동기화되도록 한다.
        """
        conn = self._get_conn()
        conn.execute(
            "UPDATE files SET deleted = 1, version = version + 1, "
            "sync_status = 'pending', modified_at = ? "
            "WHERE virtual_path = ?",
            (time.time(), virtual_path),
        )
        conn.commit()

    def list_expired_tombstones(self, retention_seconds: float) -> list[str]:
        """보관기간이 지난 tombstone의 virtual_path 목록을 반환한다(삭제하지 않음).

        레코드 모드에서 서버 purge 대상 record_id를 계산하기 위해, 로컬 삭제 전에
        만료 tombstone 경로를 먼저 조회하는 용도.
        """
        cutoff = time.time() - retention_seconds
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT virtual_path FROM files WHERE deleted = 1 AND modified_at < ?",
            (cutoff,),
        )
        return [row["virtual_path"] for row in cursor.fetchall()]

    def purge_expired_tombstones(self, retention_seconds: float) -> int:
        """보관기간이 지난 tombstone을 물리적으로 제거한다 (GC).

        deleted=1이고 modified_at이 (현재시각 - retention_seconds)보다 오래된
        레코드만 삭제한다. 활성(deleted=0) 레코드는 절대 삭제하지 않는다.

        Args:
            retention_seconds: tombstone 보관기간(초).

        Returns:
            삭제된 tombstone 레코드 수.
        """
        cutoff = time.time() - retention_seconds
        conn = self._get_conn()
        cursor = conn.execute(
            "DELETE FROM files WHERE deleted = 1 AND modified_at < ?",
            (cutoff,),
        )
        conn.commit()
        return cursor.rowcount if cursor.rowcount is not None else 0

    def lookup(self, virtual_path: str) -> FileMetadata | None:
        """가상 경로로 파일 메타데이터를 조회한다.

        tombstone(deleted=1)은 존재하지 않는 것으로 간주하여 None을 반환한다.
        """
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT virtual_path, source_id, physical_path, file_size, "
            "created_at, modified_at, version, device_id, sync_status, deleted, "
            "evicted, COALESCE(replication_status, 'none') AS replication_status "
            "FROM files WHERE virtual_path = ? AND deleted = 0",
            (virtual_path,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return self._row_to_metadata(row)

    def lookup_any(self, virtual_path: str) -> FileMetadata | None:
        """tombstone을 포함하여 가상 경로로 레코드를 조회한다 (동기화 병합용)."""
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT virtual_path, source_id, physical_path, file_size, "
            "created_at, modified_at, version, device_id, sync_status, deleted "
            "FROM files WHERE virtual_path = ?",
            (virtual_path,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return FileMetadata(
            virtual_path=row["virtual_path"],
            source_id=row["source_id"],
            physical_path=row["physical_path"],
            file_size=row["file_size"],
            created_at=row["created_at"],
            modified_at=row["modified_at"],
            version=row["version"],
            device_id=row["device_id"],
            sync_status=row["sync_status"],
            deleted=bool(row["deleted"]),
        )

    def live_physical_paths_for_device(
        self, device_id: str
    ) -> set[tuple[str, str]]:
        """orphan GC용 보존 집합을 반환한다.

        삭제되지 않은(deleted=0) 레코드 중, 현재 디바이스 소유(device_id 일치)
        이거나 소유자 미지정(device_id IS NULL, 레거시)인 것의
        (source_id, physical_path) 집합을 반환한다.

        이 집합에 포함된 물리 파일은 활성 metadata가 참조하므로 GC 대상에서
        제외(보존)해야 한다.
        """
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT source_id, physical_path FROM files "
            "WHERE deleted = 0 AND (device_id = ? OR device_id IS NULL)",
            (device_id,),
        )
        return {
            (row["source_id"], row["physical_path"])
            for row in cursor.fetchall()
        }

    # --- 디렉토리 메타데이터 ---

    def insert_directory(self, virtual_path: str, created_at: float) -> None:
        """디렉토리 메타데이터를 삽입한다."""
        conn = self._get_conn()
        conn.execute(
            "INSERT OR IGNORE INTO directories (virtual_path, created_at) "
            "VALUES (?, ?)",
            (virtual_path, created_at),
        )
        conn.commit()

    def lookup_directory(self, virtual_path: str) -> bool:
        """디렉토리가 메타데이터에 등록되어 있는지 확인한다."""
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT 1 FROM directories WHERE virtual_path = ?",
            (virtual_path,),
        )
        return cursor.fetchone() is not None

    def delete_directory_entry(self, virtual_path: str) -> None:
        """디렉토리 메타데이터를 삭제한다."""
        conn = self._get_conn()
        conn.execute(
            "DELETE FROM directories WHERE virtual_path = ?",
            (virtual_path,),
        )
        conn.commit()

    # --- 디렉토리 작업 ---

    def list_entries(self, directory_path: str) -> list[EntryInfo]:
        """디렉토리 하위의 직접 엔트리 목록을 반환한다."""
        conn = self._get_conn()

        if not directory_path.endswith("/"):
            directory_path += "/"

        results: dict[str, EntryInfo] = {}

        cursor = conn.execute(
            "SELECT virtual_path, file_size, created_at, modified_at "
            "FROM files WHERE virtual_path LIKE ? || '%' AND deleted = 0",
            (directory_path,),
        )
        for row in cursor.fetchall():
            vpath: str = row["virtual_path"]
            relative = vpath[len(directory_path):]
            if not relative:
                continue
            if "/" not in relative:
                results[relative] = EntryInfo(
                    name=relative,
                    is_directory=False,
                    file_size=row["file_size"],
                    created_at=row["created_at"],
                    modified_at=row["modified_at"],
                )
            else:
                dir_name = relative.split("/")[0]
                if dir_name not in results:
                    results[dir_name] = EntryInfo(
                        name=dir_name,
                        is_directory=True,
                        file_size=0,
                        created_at=row["created_at"],
                        modified_at=row["modified_at"],
                    )

        cursor = conn.execute(
            "SELECT virtual_path, created_at "
            "FROM directories WHERE virtual_path LIKE ? || '%'",
            (directory_path,),
        )
        for row in cursor.fetchall():
            vpath = row["virtual_path"]
            relative = vpath[len(directory_path):]
            if not relative:
                continue
            relative = relative.rstrip("/")
            if "/" not in relative and relative not in results:
                results[relative] = EntryInfo(
                    name=relative,
                    is_directory=True,
                    file_size=0,
                    created_at=row["created_at"],
                    modified_at=row["created_at"],
                )

        return list(results.values())

    def rename_path(self, old_path: str, new_path: str) -> None:
        """파일의 가상 경로를 변경한다.

        file_chunks는 virtual_path로 키잉되므로 청크 매니페스트도 함께 옮긴다.
        """
        conn = self._get_conn()
        conn.execute(
            "UPDATE files SET virtual_path = ? WHERE virtual_path = ?",
            (new_path, old_path),
        )
        conn.execute(
            "UPDATE file_chunks SET virtual_path = ? WHERE virtual_path = ?",
            (new_path, old_path),
        )
        conn.commit()

    def rename_directory(self, old_prefix: str, new_prefix: str) -> None:
        """디렉토리 이동 시 하위 모든 파일의 가상 경로 접두사를 갱신한다."""
        conn = self._get_conn()
        conn.execute(
            "UPDATE files SET virtual_path = ? || SUBSTR(virtual_path, ?) "
            "WHERE virtual_path LIKE ? || '%'",
            (new_prefix, len(old_prefix) + 1, old_prefix),
        )
        conn.execute(
            "UPDATE directories SET virtual_path = ? || SUBSTR(virtual_path, ?) "
            "WHERE virtual_path LIKE ? || '%'",
            (new_prefix, len(old_prefix) + 1, old_prefix),
        )
        conn.execute(
            "UPDATE file_chunks SET virtual_path = ? || SUBSTR(virtual_path, ?) "
            "WHERE virtual_path LIKE ? || '%'",
            (new_prefix, len(old_prefix) + 1, old_prefix),
        )
        conn.commit()

    # --- 트랜잭션 관리 ---

    def begin_transaction(self) -> None:
        """명시적 트랜잭션을 시작한다."""
        self._get_conn().execute("BEGIN IMMEDIATE")

    def commit(self) -> None:
        """현재 트랜잭션을 커밋한다."""
        self._get_conn().commit()

    def rollback(self) -> None:
        """현재 트랜잭션을 롤백한다."""
        self._get_conn().rollback()

    def close(self) -> None:
        """현재 스레드의 데이터베이스 연결을 닫는다."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

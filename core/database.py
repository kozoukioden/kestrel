"""Thread-safe SQLite WAL persistence layer for Kestrel."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from core.config import DB_PATH, DEFAULT_DOWNLOAD_DIR, ensure_directories

_DEFAULT_RULES = [
    ("rule-x-media", "X / Twitter Video", "x.com,*.x.com,twitter.com,*.twitter.com,video.twimg.com,*.twimg.com", "*", "Media/X", "{author} - {title}.{ext}", 1, 10),
    ("rule-social-media", "Social Media Video", "instagram.com,*.instagram.com,tiktok.com,*.tiktok.com,youtube.com,*.youtube.com,youtu.be,*.youtu.be,reddit.com,*.reddit.com", "*", "Media/Social", "{filename}", 1, 20),
    ("rule-archives", "Archives", "*", "zip,rar,7z,tar,gz,xz,bz2", "Archives", "{filename}", 1, 30),
    ("rule-docs", "Documents", "*", "pdf,doc,docx,xls,xlsx,ppt,pptx,epub", "Documents", "{filename}", 1, 40),
    ("rule-software", "Software & Images", "*", "exe,msi,iso,dmg,appimage,whl", "Software", "{filename}", 1, 50),
    ("rule-audio", "Audio & Podcasts", "*", "mp3,flac,opus,m4a,m4b,wav", "Audio", "{filename}", 1, 60),
]

_DEFAULT_SETTINGS = {
    "default_save_dir": str(DEFAULT_DOWNLOAD_DIR),
    "max_concurrent_downloads": "4",
    "default_connections": "12",
    "global_speed_limit_bps": "0",
    "focus_throttle_enabled": "1",
    "focus_throttle_bps": str(2 * 1024 * 1024),
    "auto_extract_archives": "1",
    "delete_archive_after_extract": "0",
    "virustotal_api_key": "",
    "lan_deck_enabled": "0",
    "theme": "dark",
}


class Database:
    """SQLite WAL store managing downloads, rules, profiles, passwords, and bandwidth savings."""

    def __init__(self, db_path: Path | None = None) -> None:
        ensure_directories()
        self.db_path = db_path or DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Cursor]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                yield cur
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self.tx() as cur:
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS downloads (
                    id TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    final_url TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    save_dir TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    status TEXT NOT NULL,
                    total_bytes INTEGER DEFAULT 0,
                    downloaded_bytes INTEGER DEFAULT 0,
                    tunnel_tier TEXT DEFAULT 'DIRECT',
                    http_protocol TEXT DEFAULT 'HTTP/2',
                    remote_ip TEXT DEFAULT '',
                    accept_ranges INTEGER DEFAULT 1,
                    connections INTEGER DEFAULT 8,
                    source_kind TEXT DEFAULT 'direct',
                    category TEXT DEFAULT 'General',
                    mime_type TEXT DEFAULT 'application/octet-stream',
                    thumbnail_url TEXT,
                    page_url TEXT,
                    error_message TEXT,
                    headers_json TEXT DEFAULT '{}',
                    meta_json TEXT DEFAULT '{}',
                    segments_json TEXT DEFAULT '[]',
                    security_json TEXT DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    completed_at REAL
                );

                CREATE TABLE IF NOT EXISTS domain_profiles (
                    domain TEXT PRIMARY KEY,
                    preferred_tier TEXT NOT NULL,
                    max_connections INTEGER DEFAULT 8,
                    avg_speed_bps REAL DEFAULT 0.0,
                    last_headers_json TEXT DEFAULT '{}',
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS routing_rules (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    domain_pattern TEXT NOT NULL,
                    ext_pattern TEXT NOT NULL,
                    target_subdir TEXT NOT NULL,
                    filename_template TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    priority INTEGER DEFAULT 100
                );

                CREATE TABLE IF NOT EXISTS archive_passwords (
                    id TEXT PRIMARY KEY,
                    password TEXT NOT NULL UNIQUE,
                    label TEXT DEFAULT '',
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS savings_ledger (
                    id TEXT PRIMARY KEY,
                    feature TEXT NOT NULL,
                    description TEXT NOT NULL,
                    full_bytes INTEGER NOT NULL,
                    fetched_bytes INTEGER NOT NULL,
                    saved_bytes INTEGER NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS telemetry_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    speed_bps REAL NOT NULL,
                    active_count INTEGER NOT NULL,
                    tier TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS radar_items (
                    id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    captured_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

            existing_rules = cur.execute("SELECT COUNT(*) FROM routing_rules").fetchone()[0]
            if existing_rules == 0:
                cur.executemany(
                    """
                    INSERT INTO routing_rules (id, name, domain_pattern, ext_pattern, target_subdir, filename_template, enabled, priority)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    _DEFAULT_RULES,
                )

            for k, v in _DEFAULT_SETTINGS.items():
                cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))

    # --- Settings ---
    def get_all_settings(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
            return {r["key"]: r["value"] for r in rows}

    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self.tx() as cur:
            cur.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # --- Downloads ---
    def upsert_download(self, record: dict[str, Any]) -> None:
        with self.tx() as cur:
            cur.execute(
                """
                INSERT INTO downloads (
                    id, url, final_url, filename, save_dir, file_path, status,
                    total_bytes, downloaded_bytes, tunnel_tier, http_protocol, remote_ip,
                    accept_ranges, connections, source_kind, category, mime_type,
                    thumbnail_url, page_url, error_message, headers_json, meta_json,
                    segments_json, security_json, created_at, updated_at, completed_at
                ) VALUES (
                    :id, :url, :final_url, :filename, :save_dir, :file_path, :status,
                    :total_bytes, :downloaded_bytes, :tunnel_tier, :http_protocol, :remote_ip,
                    :accept_ranges, :connections, :source_kind, :category, :mime_type,
                    :thumbnail_url, :page_url, :error_message, :headers_json, :meta_json,
                    :segments_json, :security_json, :created_at, :updated_at, :completed_at
                )
                ON CONFLICT(id) DO UPDATE SET
                    final_url=excluded.final_url,
                    filename=excluded.filename,
                    save_dir=excluded.save_dir,
                    file_path=excluded.file_path,
                    status=excluded.status,
                    total_bytes=excluded.total_bytes,
                    downloaded_bytes=excluded.downloaded_bytes,
                    tunnel_tier=excluded.tunnel_tier,
                    http_protocol=excluded.http_protocol,
                    remote_ip=excluded.remote_ip,
                    accept_ranges=excluded.accept_ranges,
                    connections=excluded.connections,
                    category=excluded.category,
                    mime_type=excluded.mime_type,
                    thumbnail_url=excluded.thumbnail_url,
                    error_message=excluded.error_message,
                    headers_json=excluded.headers_json,
                    meta_json=excluded.meta_json,
                    segments_json=excluded.segments_json,
                    security_json=excluded.security_json,
                    updated_at=excluded.updated_at,
                    completed_at=excluded.completed_at
                """,
                record,
            )

    def get_download(self, download_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM downloads WHERE id = ?", (download_id,)).fetchone()
            return dict(row) if row else None

    def list_downloads(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM downloads ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def find_duplicate_by_url_or_hash(self, url: str, sha256: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM downloads WHERE (url = ? OR final_url = ?) AND status = 'completed' LIMIT 1",
                (url, url),
            ).fetchone()
            if row:
                return dict(row)
            if sha256:
                rows = self._conn.execute("SELECT * FROM downloads WHERE status = 'completed'").fetchall()
                for r in rows:
                    sec = json.loads(r["security_json"] or "{}")
                    if sec.get("sha256") == sha256:
                        return dict(r)
            return None

    def delete_download(self, download_id: str) -> None:
        with self.tx() as cur:
            cur.execute("DELETE FROM downloads WHERE id = ?", (download_id,))

    def delete_completed_downloads(self) -> list[str]:
        with self.tx() as cur:
            rows = cur.execute("SELECT id FROM downloads WHERE status = 'completed'").fetchall()
            cur.execute("DELETE FROM downloads WHERE status = 'completed'")
            return [str(r["id"]) for r in rows]

    # --- Domain Transport Memory ---
    def get_domain_profile(self, domain: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM domain_profiles WHERE domain = ?", (domain.lower(),)).fetchone()
            return dict(row) if row else None

    def upsert_domain_profile(
        self,
        domain: str,
        preferred_tier: str,
        max_connections: int = 8,
        avg_speed_bps: float = 0.0,
        last_headers: dict[str, str] | None = None,
    ) -> None:
        with self.tx() as cur:
            cur.execute(
                """
                INSERT INTO domain_profiles (domain, preferred_tier, max_connections, avg_speed_bps, last_headers_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(domain) DO UPDATE SET
                    preferred_tier=excluded.preferred_tier,
                    max_connections=excluded.max_connections,
                    avg_speed_bps=CASE WHEN excluded.avg_speed_bps > 0 THEN excluded.avg_speed_bps ELSE domain_profiles.avg_speed_bps END,
                    last_headers_json=excluded.last_headers_json,
                    updated_at=excluded.updated_at
                """,
                (domain.lower(), preferred_tier, max_connections, avg_speed_bps, json.dumps(last_headers or {}), time.time()),
            )

    def list_domain_profiles(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM domain_profiles ORDER BY updated_at DESC").fetchall()
            return [dict(r) for r in rows]

    # --- Routing Rules ---
    def list_routing_rules(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM routing_rules ORDER BY priority ASC, name ASC").fetchall()
            return [dict(r) for r in rows]

    def upsert_routing_rule(self, rule: dict[str, Any]) -> None:
        with self.tx() as cur:
            cur.execute(
                """
                INSERT INTO routing_rules (id, name, domain_pattern, ext_pattern, target_subdir, filename_template, enabled, priority)
                VALUES (:id, :name, :domain_pattern, :ext_pattern, :target_subdir, :filename_template, :enabled, :priority)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    domain_pattern=excluded.domain_pattern,
                    ext_pattern=excluded.ext_pattern,
                    target_subdir=excluded.target_subdir,
                    filename_template=excluded.filename_template,
                    enabled=excluded.enabled,
                    priority=excluded.priority
                """,
                rule,
            )

    def delete_routing_rule(self, rule_id: str) -> None:
        with self.tx() as cur:
            cur.execute("DELETE FROM routing_rules WHERE id = ?", (rule_id,))

    # --- Archive Passwords ---
    def list_passwords(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM archive_passwords ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def list_passwords_masked(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, label, created_at FROM archive_passwords ORDER BY created_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def add_password(self, password: str, label: str = "") -> str:
        pid = uuid.uuid4().hex[:12]
        with self.tx() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO archive_passwords (id, password, label, created_at) VALUES (?, ?, ?, ?)",
                (pid, password, label, time.time()),
            )
        return pid

    def delete_password(self, pid: str) -> None:
        with self.tx() as cur:
            cur.execute("DELETE FROM archive_passwords WHERE id = ?", (pid,))

    # --- Bandwidth Savings Ledger ---
    def record_saving(self, feature: str, description: str, full_bytes: int, fetched_bytes: int) -> None:
        saved = max(0, full_bytes - fetched_bytes)
        with self.tx() as cur:
            cur.execute(
                """
                INSERT INTO savings_ledger (id, feature, description, full_bytes, fetched_bytes, saved_bytes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (uuid.uuid4().hex[:12], feature, description, full_bytes, fetched_bytes, saved, time.time()),
            )

    def get_savings_summary(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM savings_ledger ORDER BY created_at DESC LIMIT 50").fetchall()
            totals = self._conn.execute(
                "SELECT feature, COALESCE(SUM(saved_bytes), 0) AS total_saved, COALESCE(SUM(fetched_bytes), 0) AS total_fetched, COUNT(*) AS cnt FROM savings_ledger GROUP BY feature"
            ).fetchall()
            by_feature = {r["feature"]: {"saved_bytes": r["total_saved"], "fetched_bytes": r["total_fetched"], "count": r["cnt"]} for r in totals}
            total_saved = sum(v["saved_bytes"] for v in by_feature.values())
            return {
                "total_saved_bytes": total_saved,
                "by_feature": by_feature,
                "recent": [dict(r) for r in rows],
            }

    # --- Telemetry Samples ---
    def add_telemetry_sample(self, speed_bps: float, active_count: int, tier: str) -> None:
        with self.tx() as cur:
            cur.execute(
                "INSERT INTO telemetry_samples (ts, speed_bps, active_count, tier) VALUES (?, ?, ?, ?)",
                (time.time(), speed_bps, active_count, tier),
            )
            cur.execute("DELETE FROM telemetry_samples WHERE id NOT IN (SELECT id FROM telemetry_samples ORDER BY id DESC LIMIT 360)")

    def get_telemetry_samples(self, limit: int = 120) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, speed_bps, active_count, tier FROM telemetry_samples ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    # --- Radar Items ---
    def upsert_radar_item(self, item_id: str, payload: dict[str, Any], captured_at: float) -> None:
        with self.tx() as cur:
            cur.execute(
                """
                INSERT INTO radar_items (id, payload_json, captured_at) VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET payload_json=excluded.payload_json, captured_at=excluded.captured_at
                """,
                (item_id, json.dumps(payload), captured_at),
            )
            cur.execute("DELETE FROM radar_items WHERE id NOT IN (SELECT id FROM radar_items ORDER BY captured_at DESC LIMIT 200)")

    def list_radar_items(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT payload_json FROM radar_items ORDER BY captured_at DESC").fetchall()
            return [json.loads(r["payload_json"]) for r in rows]

    def clear_radar_items(self) -> None:
        with self.tx() as cur:
            cur.execute("DELETE FROM radar_items")

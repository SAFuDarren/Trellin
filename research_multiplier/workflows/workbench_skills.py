"""Workspace Skills library (Agent Skills format) and runtime presence tracking (#250)."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
from pathlib import Path
import re
import socket
import sqlite3
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from research_multiplier.models.connections import ConnectionError as ModelConnectionError
from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError

MAX_REQUEST_BYTES = 120_000
_MAX_IMPORT_BYTES = 64_000
_MAX_SKILLS = 100
_MAX_REVISION = 2**53 - 1
_RECENTLY_LOST_HOURS = 24
_SLUG_RE = re.compile(r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*")
_SOURCE_TYPES = {"manual", "folder", "url"}

_SCHEMA = """
    CREATE TABLE IF NOT EXISTS team_skills (
        workspace_id TEXT NOT NULL,
        id TEXT NOT NULL,
        slug TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision > 0),
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        body TEXT NOT NULL,
        source_type TEXT NOT NULL CHECK (source_type IN ('manual', 'folder', 'url')),
        source_ref TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (workspace_id, id),
        UNIQUE (workspace_id, slug)
    );
    CREATE TABLE IF NOT EXISTS runtime_presence (
        workspace_id TEXT NOT NULL,
        runtime_id TEXT NOT NULL,
        name TEXT NOT NULL,
        provider TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('online', 'offline', 'recently_lost')),
        reason TEXT NOT NULL,
        last_seen_at TEXT,
        checked_at TEXT NOT NULL,
        PRIMARY KEY (workspace_id, runtime_id)
    );
"""


class SkillsLibraryError(ValueError):
    pass


def _settings_file():
    return settings_directory() / "team-skills.sqlite3"


def _now_utc(now=None):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    raw = str(now).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    parsed = datetime.fromisoformat(raw)
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(dt):
    return _now_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def _uuid_str(value):
    if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value:
        raise ValueError
    return value


def _text(value, limit, *, required=False, multiline=False):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError
    value.encode("utf-8")
    allowed = "\t\r\n" if multiline else ""
    if any((ord(ch) < 32 or 127 <= ord(ch) < 160) and ch not in allowed for ch in value):
        raise ValueError
    value = value.strip()
    if required and not value:
        raise ValueError
    return value


def _slugify(value):
    raw = re.sub(r"[^a-z0-9.-]+", "-", (value or "").strip().lower()).strip(".-")
    raw = re.sub(r"[-]{2,}", "-", raw)
    if not raw or not raw[0].isalpha():
        raw = f"skill-{raw}" if raw else "custom-skill"
    raw = raw[:64].rstrip(".-")
    return raw if _SLUG_RE.fullmatch(raw) else "custom-skill"


def _sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_skill_markdown(raw_text, *, fallback_name="Untitled skill"):
    """Parse Agent Skills SKILL.md format (optional YAML frontmatter + markdown body)."""
    text = (raw_text or "").replace("\r\n", "\n").strip()
    warnings = []
    name = ""
    description = ""
    body = text

    if text.startswith("---\n"):
        end_idx = text.find("\n---", 4)
        if end_idx != -1:
            frontmatter = text[4:end_idx]
            body = text[end_idx + 4 :].lstrip("\n")
            for line in frontmatter.splitlines():
                if ":" not in line:
                    continue
                key, val = line.split(":", 1)
                key = key.strip().lower()
                val = val.strip().strip('"').strip("'")
                if key == "name" and val:
                    name = val
                elif key == "description" and val:
                    description = val
        else:
            warnings.append("malformed_frontmatter")
    else:
        warnings.append("missing_frontmatter")

    if not name:
        heading_match = re.search(r"^#\s+(.+)$", body, flags=re.MULTILINE)
        name = heading_match.group(1).strip() if heading_match else fallback_name
    if not description:
        for para in body.split("\n\n"):
            cleaned = re.sub(r"^#+\s*", "", para.strip())
            if cleaned and not cleaned.startswith("```"):
                description = re.sub(r"\s+", " ", cleaned)[:320]
                break
    if not body.strip():
        warnings.append("empty_body")

    return {
        "name": name[:80],
        "slug": _slugify(name),
        "description": description[:400],
        "body": body[:32_000],
        "sha256": _sha256_text(raw_text or ""),
        "warnings": warnings,
    }


def _validate_public_https_url(url):
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise SkillsLibraryError("team_skills.unsafe_source")
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        raise SkillsLibraryError("team_skills.unsafe_source")
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            raise SkillsLibraryError("team_skills.unsafe_source")
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            raise SkillsLibraryError("team_skills.fetch_failed") from None
        for info in infos:
            addr = info[4][0]
            try:
                ip = ipaddress.ip_address(addr)
                if not ip.is_global:
                    raise SkillsLibraryError("team_skills.unsafe_source")
            except ValueError:
                raise SkillsLibraryError("team_skills.unsafe_source") from None
    return url


def _fetch_url_markdown(url):
    safe_url = _validate_public_https_url(url)
    req = Request(safe_url, headers={"User-Agent": "Trellin-Skills-Preview/1.0"})
    try:
        with urlopen(req, timeout=5) as resp:  # noqa: S310
            content = resp.read(_MAX_IMPORT_BYTES + 1)
    except (URLError, OSError, TimeoutError):
        raise SkillsLibraryError("team_skills.fetch_failed") from None
    if len(content) > _MAX_IMPORT_BYTES:
        raise SkillsLibraryError("team_skills.too_large")
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        raise SkillsLibraryError("team_skills.invalid") from None


def _read_folder_markdown(folder_path):
    try:
        raw = _text(folder_path, 512, required=True)
        target = Path(raw).expanduser()
        if not target.is_absolute():
            raise ValueError
        resolved = target.resolve(strict=True)
    except (OSError, ValueError):
        raise SkillsLibraryError("team_skills.not_found") from None

    skill_file = resolved / "SKILL.md" if resolved.is_dir() else resolved
    if not skill_file.is_file() or skill_file.suffix.lower() != ".md":
        raise SkillsLibraryError("team_skills.not_found")
    try:
        data = skill_file.read_bytes()
    except OSError:
        raise SkillsLibraryError("team_skills.unavailable") from None
    if len(data) > _MAX_IMPORT_BYTES:
        raise SkillsLibraryError("team_skills.too_large")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise SkillsLibraryError("team_skills.invalid") from None
    fallback_name = skill_file.parent.name if skill_file.name.upper() == "SKILL.md" else skill_file.stem
    return text, skill_file.name, fallback_name


class SkillsLibrary:
    """Manage reusable workspace skills and runtime presence state."""

    def __init__(self, workspace, *, settings_file=None):
        try:
            identifier = paths.workspace_id(workspace)
        except (OSError, ValueError):
            identifier = None
        self._workspace_id = str(identifier) if identifier is not None else None
        self._file = Path(settings_file) if settings_file is not None else None

    @property
    def workspace_id(self):
        return self._workspace_id

    @contextmanager
    def _database(self):
        if self._workspace_id is None:
            raise SkillsLibraryError("team_skills.unavailable")
        try:
            file = self._file if self._file is not None else _settings_file()
            with private_database(file, write=False) as db:
                if db is not None:
                    db.row_factory = sqlite3.Row
                    db.execute("BEGIN")
                yield db
        except (OSError, sqlite3.Error, LibraryError):
            raise SkillsLibraryError("team_skills.unavailable") from None

    @contextmanager
    def _write_database(self):
        if self._workspace_id is None:
            raise SkillsLibraryError("team_skills.unavailable")
        try:
            file = self._file if self._file is not None else _settings_file()
            with private_database(file, write=True) as db:
                if db is None:
                    raise SkillsLibraryError("team_skills.unavailable")
                db.row_factory = sqlite3.Row
                db.executescript(_SCHEMA)
                yield db
        except SkillsLibraryError:
            raise
        except (OSError, sqlite3.Error, LibraryError):
            raise SkillsLibraryError("team_skills.unavailable") from None

    def preview_import(self, document, *, url_fetcher=None):
        """Parse and preview a skill from a local folder, HTTPS URL, or raw markdown without saving."""
        if not isinstance(document, dict) or not set(document).issubset({"source_type", "source_ref", "raw_markdown"}):
            raise SkillsLibraryError("team_skills.invalid")
        source_type = document.get("source_type")
        if source_type not in _SOURCE_TYPES:
            raise SkillsLibraryError("team_skills.invalid")
        warnings = []
        if source_type == "folder":
            raw_path = document.get("source_ref")
            raw_text, display_name, fallback_name = _read_folder_markdown(raw_path)
            source_ref = f"folder:{display_name}"
        elif source_type == "url":
            try:
                url = _text(document.get("source_ref"), 512, required=True)
            except ValueError:
                raise SkillsLibraryError("team_skills.invalid") from None
            _validate_public_https_url(url)
            fetcher = url_fetcher or _fetch_url_markdown
            raw_text = fetcher(url)
            source_ref = url
            fallback_name = Path(urlparse(url).path).stem or "Imported skill"
            warnings.append("external_url_review_required")
        else:
            try:
                raw_text = _text(document.get("raw_markdown"), _MAX_IMPORT_BYTES, required=True, multiline=True)
                source_ref = _text(document.get("source_ref", "manual"), 240) or "manual"
            except ValueError:
                raise SkillsLibraryError("team_skills.invalid") from None
            fallback_name = "Custom skill"

        parsed = parse_skill_markdown(raw_text, fallback_name=fallback_name)
        return {
            "preview": {
                **parsed,
                "source_type": source_type,
                "source_ref": source_ref,
                "warnings": [*warnings, *parsed["warnings"]],
            }
        }

    def list(self, agents=None):
        usage_map: dict[str, list[dict[str, str]]] = {}
        for agent in agents or []:
            entry = {"id": str(agent.get("id", "")), "name": str(agent.get("name", ""))}
            for ref in agent.get("skills", []) or []:
                usage_map.setdefault(str(ref), []).append(entry)

        with self._database() as db:
            if db is None or not has_table(db, "team_skills"):
                return {"workspace_id": self._workspace_id, "skills": []}
            rows = db.execute(
                """
                SELECT id, slug, revision, name, description, body,
                       source_type, source_ref, sha256, created_at, updated_at
                FROM team_skills
                WHERE workspace_id = ?
                ORDER BY lower(name) ASC, id ASC
                """,
                (self._workspace_id,),
            ).fetchall()

        skills = []
        for row in rows:
            seen_ids = set()
            used_by = []
            for key in (row["slug"], row["id"]):
                for agent_ref in usage_map.get(key, []):
                    if agent_ref["id"] not in seen_ids:
                        seen_ids.add(agent_ref["id"])
                        used_by.append(agent_ref)
            skills.append(
                {
                    "id": row["id"],
                    "slug": row["slug"],
                    "revision": row["revision"],
                    "name": row["name"],
                    "description": row["description"],
                    "body": row["body"],
                    "source_type": row["source_type"],
                    "source_ref": row["source_ref"],
                    "sha256": row["sha256"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "used_by_agents": used_by,
                }
            )
        return {"workspace_id": self._workspace_id, "skills": skills}

    def save(self, document):
        allowed = {"id", "revision", "slug", "name", "description", "body", "source_type", "source_ref"}
        if not isinstance(document, dict) or not set(document).issubset(allowed):
            raise SkillsLibraryError("team_skills.invalid")
        try:
            skill_id = _uuid_str(document["id"]) if document.get("id") else str(uuid4())
            revision = document.get("revision", 0)
            if type(revision) is not int or not 0 <= revision <= _MAX_REVISION:
                raise ValueError
            name = _text(document.get("name"), 80, required=True)
            slug_raw = document.get("slug")
            slug = _slugify(slug_raw if isinstance(slug_raw, str) and slug_raw.strip() else name)
            if not _SLUG_RE.fullmatch(slug):
                raise ValueError
            description = _text(document.get("description", ""), 400, multiline=True)
            body = _text(document.get("body"), 32_000, required=True, multiline=True)
            source_type = document.get("source_type", "manual")
            if source_type not in _SOURCE_TYPES:
                raise ValueError
            source_ref = _text(document.get("source_ref", "manual"), 512) or "manual"
        except ValueError:
            raise SkillsLibraryError("team_skills.invalid") from None

        now = _iso(datetime.now(timezone.utc))
        digest = _sha256_text(body)

        with self._write_database() as db:
            existing = db.execute(
                "SELECT revision, created_at FROM team_skills WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, skill_id),
            ).fetchone()
            slug_owner = db.execute(
                "SELECT id FROM team_skills WHERE workspace_id = ? AND slug = ?",
                (self._workspace_id, slug),
            ).fetchone()
            if slug_owner is not None and slug_owner["id"] != skill_id:
                raise SkillsLibraryError("team_skills.conflict")

            if existing is None:
                if revision != 0:
                    raise SkillsLibraryError("team_skills.conflict")
                (count,) = db.execute(
                    "SELECT count(*) FROM team_skills WHERE workspace_id = ?",
                    (self._workspace_id,),
                ).fetchone()
                if count >= _MAX_SKILLS:
                    raise SkillsLibraryError("team_skills.limit")
                next_rev = 1
                created_at = now
                db.execute(
                    """
                    INSERT INTO team_skills (
                        workspace_id, id, slug, revision, name, description, body,
                        source_type, source_ref, sha256, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._workspace_id,
                        skill_id,
                        slug,
                        next_rev,
                        name,
                        description,
                        body,
                        source_type,
                        source_ref,
                        digest,
                        created_at,
                        now,
                    ),
                )
            else:
                if revision != existing["revision"] or revision == _MAX_REVISION:
                    raise SkillsLibraryError("team_skills.conflict")
                next_rev = revision + 1
                created_at = existing["created_at"]
                db.execute(
                    """
                    UPDATE team_skills
                    SET slug = ?, revision = ?, name = ?, description = ?, body = ?,
                        source_type = ?, source_ref = ?, sha256 = ?, updated_at = ?
                    WHERE workspace_id = ? AND id = ?
                    """,
                    (
                        slug,
                        next_rev,
                        name,
                        description,
                        body,
                        source_type,
                        source_ref,
                        digest,
                        now,
                        self._workspace_id,
                        skill_id,
                    ),
                )
        return {
            "skill": {
                "id": skill_id,
                "slug": slug,
                "revision": next_rev,
                "name": name,
                "description": description,
                "body": body,
                "source_type": source_type,
                "source_ref": source_ref,
                "sha256": digest,
                "created_at": created_at,
                "updated_at": now,
                "used_by_agents": [],
            }
        }

    def delete(self, document):
        if not isinstance(document, dict) or not set(document).issubset({"id", "revision"}):
            raise SkillsLibraryError("team_skills.invalid")
        try:
            skill_id = _uuid_str(document.get("id"))
            revision = document.get("revision")
            if revision is not None and (type(revision) is not int or not 1 <= revision <= _MAX_REVISION):
                raise ValueError
        except ValueError:
            raise SkillsLibraryError("team_skills.invalid") from None

        with self._write_database() as db:
            existing = db.execute(
                "SELECT revision FROM team_skills WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, skill_id),
            ).fetchone()
            if existing is None:
                raise SkillsLibraryError("team_skills.not_found")
            if revision is not None and existing["revision"] != revision:
                raise SkillsLibraryError("team_skills.conflict")
            db.execute(
                "DELETE FROM team_skills WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, skill_id),
            )
        return {"deleted": True, "id": skill_id}

    def runtime_presence(self, registry, *, now=None):
        """Return online, offline, and recently_lost runtime presence with reason and last_seen_at."""
        try:
            connections = registry.list()
        except ModelConnectionError:
            raise SkillsLibraryError("team_skills.unavailable") from None

        now_dt = _now_utc(now)
        now_iso = _iso(now_dt)
        recent_cutoff = now_dt - timedelta(hours=_RECENTLY_LOST_HOURS)
        runtimes = []

        with self._write_database() as db:
            prev_rows = {
                row["runtime_id"]: dict(row)
                for row in db.execute(
                    """
                    SELECT runtime_id, name, provider, state, reason, last_seen_at, checked_at
                    FROM runtime_presence
                    WHERE workspace_id = ?
                    """,
                    (self._workspace_id,),
                ).fetchall()
            }

            seen_ids = set()
            for conn in connections:
                rid = str(conn.get("id", ""))
                if not rid:
                    continue
                seen_ids.add(rid)
                name = str(conn.get("name") or conn.get("model") or conn.get("provider") or rid)
                provider = str(conn.get("provider") or "unknown")
                status = str(conn.get("status") or "untested")
                prev = prev_rows.get(rid)
                prev_seen = prev.get("last_seen_at") if prev else None
                detail = str(conn.get("last_error") or conn.get("error") or "").strip()

                if status == "connected":
                    state = "online"
                    reason = "Connected and ready"
                    last_seen_at = now_iso
                else:
                    last_seen_at = prev_seen
                    was_recently_online = False
                    if prev_seen:
                        try:
                            was_recently_online = _now_utc(prev_seen) >= recent_cutoff
                        except ValueError:
                            was_recently_online = False
                    if was_recently_online:
                        state = "recently_lost"
                        reason = detail or f"Connection status changed to {status}"
                    else:
                        state = "offline"
                        reason = detail or (
                            "Not yet verified" if status == "untested" else f"Connection unavailable ({status})"
                        )

                db.execute(
                    """
                    INSERT INTO runtime_presence (
                        workspace_id, runtime_id, name, provider, state, reason, last_seen_at, checked_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(workspace_id, runtime_id) DO UPDATE SET
                        name = excluded.name,
                        provider = excluded.provider,
                        state = excluded.state,
                        reason = excluded.reason,
                        last_seen_at = excluded.last_seen_at,
                        checked_at = excluded.checked_at
                    """,
                    (self._workspace_id, rid, name, provider, state, reason, last_seen_at, now_iso),
                )
                runtimes.append(
                    {
                        "id": rid,
                        "name": name,
                        "provider": provider,
                        "state": state,
                        "reason": reason,
                        "last_seen_at": last_seen_at,
                        "checked_at": now_iso,
                    }
                )

            # Previously seen runtimes removed from active connections show as recently_lost or offline.
            for rid, prev in prev_rows.items():
                if rid in seen_ids:
                    continue
                prev_seen = prev.get("last_seen_at")
                was_recent = False
                if prev_seen:
                    try:
                        was_recent = _now_utc(prev_seen) >= recent_cutoff
                    except ValueError:
                        was_recent = False
                state = "recently_lost" if was_recent else "offline"
                reason = "Runtime disconnected or removed from model connections"
                runtimes.append(
                    {
                        "id": rid,
                        "name": prev["name"],
                        "provider": prev["provider"],
                        "state": state,
                        "reason": reason,
                        "last_seen_at": prev_seen,
                        "checked_at": now_iso,
                    }
                )

        order = {"online": 0, "recently_lost": 1, "offline": 2}
        runtimes.sort(key=lambda item: (order.get(item["state"], 3), item["name"].lower(), item["id"]))
        return {"workspace_id": self._workspace_id, "runtimes": runtimes}

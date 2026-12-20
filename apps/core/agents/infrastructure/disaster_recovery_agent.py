"""
Disaster Recovery Agent for SupremeAI 2.0
Handles automated backup and recovery procedures to ensure system resilience.
"""

import asyncio
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
import zipfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from core.cache.redis_manager import redis_manager
from core.config import settings
from core.llm.token_deductor import TokenDeductor
from core.monitoring.logging_config import logger
from core.utils.background_tasks import track_task

# বাংলা মন্তব্য: এটি শুধু private staging, backup destination নয়।
DR_STAGING_DIR = os.getenv("DR_STAGING_DIR", os.path.join(tempfile.gettempdir(), "supremeai-dr"))


@dataclass
class BackupResult:
    """Data class to hold backup operation results."""

    backup_id: str
    timestamp: datetime
    size_bytes: int
    location: str
    status: str  # success, failed, partial
    verification_hash: str
    components_backed_up: list[str]
    duration_seconds: float


@dataclass
class RecoveryResult:
    """Data class to hold recovery operation results."""

    recovery_id: str
    timestamp: datetime
    backup_id: str
    status: str  # success, failed, partial
    recovered_components: list[str]
    duration_seconds: float
    notes: str


class DisasterRecoveryAgent:
    """Agent that handles automated backup and recovery procedures."""

    def __init__(self):
        self.name = "Disaster Recovery Agent"
        self.durable_destination = self._parse_durable_destination()
        self.token_deductor = TokenDeductor()
        self.backup_history_key = "disaster_recovery:backup_history"
        self.recovery_history_key = "disaster_recovery:recovery_history"
        self.recovery_plan_key = "disaster_recovery:recovery_plans"
        self.system_state_key = "disaster_recovery:system_state"

        # Define critical system components that need backup.
        # বাংলা: প্রতিটা component-এর paths env var দিয়ে override করা যায় (comma-separated)।
        # env var না থাকলে sensible defaults ব্যবহার হয়। এটি "zero-hardcoded" principle follow করে।
        self.critical_components = {
            "database": {
                "paths": self._env_paths(
                    "DR_DB_PATHS", [getattr(settings, "DATABASE_URL", ""), "/data/db.sqlite3"]
                ),
                "backup_method": "sql_dump",
                "restore_method": "sql_restore",
                "priority": "high",
            },
            "configuration": {
                "paths": self._env_paths("DR_CONFIG_PATHS", ["/config/", "./config/", "/etc/app/"]),
                "backup_method": "file_copy",
                "restore_method": "file_copy",
                "priority": "high",
            },
            "user_data": {
                "paths": self._env_paths(
                    "DR_USER_DATA_PATHS", ["/data/users/", "/storage/uploads/"]
                ),
                "backup_method": "archive",
                "restore_method": "extract",
                "priority": "high",
            },
            "skills": {
                "paths": self._env_paths("DR_SKILLS_PATHS", ["/skills/", "/backend/skills/"]),
                "backup_method": "archive",
                "restore_method": "extract",
                "priority": "medium",
            },
            "models": {
                "paths": self._env_paths("DR_MODELS_PATHS", ["/models/", "/backend/models/"]),
                "backup_method": "archive",
                "restore_method": "extract",
                "priority": "medium",
            },
            "logs": {
                "paths": self._env_paths("DR_LOGS_PATHS", ["/logs/", "/var/log/app/"]),
                "backup_method": "archive",
                "restore_method": "skip",
                "priority": "low",
            },
        }

        # Recovery priorities (order of restoration)
        self.recovery_priority_order = [
            "configuration",
            "database",
            "user_data",
            "skills",
            "models",
            "logs",
        ]

        # Initialize default recovery plans
        self.default_recovery_plans = {
            "minimal_service_restoration": {
                "name": "Minimal Service Restoration",
                "description": "Restore only essential services to resume basic operations",
                "components": ["configuration", "database"],
                "target_recovery_time": 300,  # 5 minutes
                "target_point_objective": 3600,  # 1 hour
            },
            "full_restoration": {
                "name": "Full System Restoration",
                "description": "Complete system restoration with all data and functionality",
                "components": list(self.critical_components.keys()),
                "target_recovery_time": 3600,  # 1 hour
                "target_point_objective": 900,  # 15 minutes
            },
            "user_data_restoration": {
                "name": "User Data Restoration",
                "description": "Restore only user data while keeping system operational",
                "components": ["user_data"],
                "target_recovery_time": 1800,  # 30 minutes
                "target_point_objective": 1800,  # 30 minutes
            },
        }

    @staticmethod
    def _env_paths(env_var: str, defaults: list[str]) -> list[str]:
        """
        env var থেকে comma-separated paths পড়ে। env var না থাকলে বা empty হলে
        defaults ফেরত দেয়। এটি "zero-hardcoded" principle মেনে চলে — deployment-এর
        সময় প্রতিটা component-এর paths env var দিয়ে override করা যায়।
        """
        val = os.environ.get(env_var, "").strip()
        if not val:
            return defaults
        return [p.strip() for p in val.split(",") if p.strip()]

    @staticmethod
    def _parse_durable_destination(location: str | None = None) -> dict[str, str] | None:
        """বাংলা: credential/query/path escape নয়; explicit object-storage destination মাত্র।"""
        raw = os.getenv("DR_BACKUP_DESTINATION", "") if location is None else location
        try:
            url = urlsplit(raw)
            if (url.scheme not in {"s3", "supabase-storage"} or not url.netloc
                    or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", url.netloc)
                    or url.query or url.fragment or "%" in raw or "\\" in raw
                    or any(c.isspace() for c in raw)):
                return None
            prefix = url.path.strip("/")
            if url.path not in {"", "/", "/" + prefix, "/" + prefix + "/"}:
                return None
            if any(p in {"", ".", ".."} or ":" in p for p in prefix.split("/")) and prefix:
                return None
            return {"scheme": url.scheme, "bucket": url.netloc, "prefix": prefix}
        except ValueError:
            return None

    def is_backup_destination_durable(self) -> bool:
        return bool(self.durable_destination)

    @staticmethod
    def _allow_local_backup() -> bool:
        # বাংলা: production-এ escape hatch দিয়েও ephemeral success নয়।
        return (os.getenv("DR_ALLOW_EPHEMERAL_BACKUP", "").lower() == "true"
                and os.getenv("ENV", "production").lower() in {"local", "development", "dev", "test", "testing"})

    @staticmethod
    def _encryption_key() -> bytes | None:
        key = os.getenv("DR_BACKUP_ENCRYPTION_KEY", "")
        if not key:
            return None
        from cryptography.fernet import Fernet
        try:
            encoded = key.encode("ascii")
            Fernet(encoded)
        except (ValueError, UnicodeError) as exc:
            raise ValueError("Invalid DR encryption key") from exc
        return encoded

    @staticmethod
    def _artifact_limit() -> int:
        # বাংলা: quota নয়, Fernet/ZIP-এর memory/decompression safety ceiling; operator overrideযোগ্য।
        limit = int(os.getenv("DR_BACKUP_MAX_BYTES", str(512 * 1024 * 1024)))
        if limit <= 0:
            raise ValueError("Invalid DR artifact size limit")
        return limit

    @staticmethod
    def _private_staging() -> Path:
        path = Path(DR_STAGING_DIR)
        if path.is_symlink():
            raise ValueError("DR staging cannot be a symlink")
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        return path

    @staticmethod
    def _storage_client(destination: dict[str, str]):
        # বাংলা: বিদ্যমান provider abstraction reuse; import কেবল backup/restore অনুরোধে।
        from database.storage_client import StorageClient
        client = StorageClient(provider="s3" if destination["scheme"] == "s3" else "supabase")
        client.bucket_name = destination["bucket"]
        return client

    async def _transfer(self, client, method: str, *args: str) -> None:
        # বাংলা: cancel হলেও worker-thread থামে না; আগে worker শেষ, তারপর caller cleanup।
        worker = asyncio.create_task(asyncio.to_thread(getattr(client, method), *args))
        try:
            result = await asyncio.shield(worker)
        except asyncio.CancelledError:
            try:
                await worker
            finally:
                raise
        if not isinstance(result, dict) or result.get("status") != "success":
            raise RuntimeError("DR storage transfer failed")

    async def _materialize_durable_artifact(
        self, location: str, expected_hash: str | None, backup_id: str, expected_size: int | None = None,
    ) -> str:
        destination = self._parse_durable_destination(location)
        configured = self.durable_destination
        if not destination or not configured:
            raise ValueError("not a durable artifact")
        prefix = configured["prefix"]
        if (destination["scheme"] != configured["scheme"]
                or destination["bucket"] != configured["bucket"]
                or not destination["prefix"].startswith(prefix + "/" if prefix else "")):
            raise ValueError("DR artifact outside configured destination")
        if not expected_hash or not re.fullmatch(r"[a-f0-9]{64}", expected_hash):
            raise ValueError("DR artifact requires a SHA256 checksum")
        # বাংলা: backup_id কখনো local path তৈরি করে না; প্রতিবার exclusive random file।
        fd, path = tempfile.mkstemp(prefix="dr-read-", suffix=".zip", dir=self._private_staging())
        os.close(fd)
        try:
            client = self._storage_client(destination)
            await self._transfer(client, "download_file", destination["prefix"], path)
            if expected_size is not None and os.path.getsize(path) != expected_size:
                raise ValueError("DR artifact size mismatch")
            if os.path.getsize(path) > self._artifact_limit():
                raise ValueError("DR artifact exceeds size limit")
            if await self._generate_file_hash(path) != expected_hash:
                raise RuntimeError("DR artifact checksum mismatch")
            if location.endswith(".enc"):
                from cryptography.fernet import Fernet
                key = self._encryption_key()
                if key is None:
                    raise ValueError("DR encryption key required")
                Path(path).write_bytes(Fernet(key).decrypt(Path(path).read_bytes()))
            self._validate_archive(path)
            return path
        except BaseException:
            Path(path).unlink(missing_ok=True)
            raise

    def apply_local_retention(self, retention_days: int | None = None) -> int:
        days = int(os.getenv("DR_BACKUP_RETENTION_DAYS", "30")) if retention_days is None else retention_days
        if days <= 0:
            raise ValueError("DR retention must be positive")
        cutoff = time.time() - days * 86400
        removed = 0
        for path in self._private_staging().iterdir():
            # বাংলা: operation directory নয়; retention-window-পেরোনো standalone residue মাত্র।
            if (not path.is_symlink() and path.is_file() and path.suffix in {".zip", ".enc"}
                    and path.stat().st_mtime < cutoff):
                path.unlink()
                removed += 1
        return removed

    @staticmethod
    def _archive_parts(name: str) -> tuple[str, ...]:
        parts = PurePosixPath(name).parts
        if (not parts or name.startswith("/")
                or any(p in {"", ".", ".."} for p in name.rstrip("/").split("/")) or "\\" in name
                or "\x00" in name or any(":" in part for part in parts)):
            raise ValueError("Unsafe DR archive path")
        return parts

    def _validate_archive(self, path: str) -> None:
        with zipfile.ZipFile(path) as archive:
            entries = {}
            total = 0
            for member in archive.infolist():
                parts = self._archive_parts(member.filename)
                mode = member.external_attr >> 16
                if parts in entries or stat.S_ISLNK(mode) or stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}:
                    raise ValueError("Unsupported DR archive member")
                entries[parts] = member.is_dir()
                total += member.file_size
            if any(parts[:i] in entries and not entries[parts[:i]]
                   for parts in entries for i in range(1, len(parts))):
                raise ValueError("DR archive file/directory conflict")
            if not entries or total > self._artifact_limit() or archive.testzip() is not None:
                raise ValueError("Invalid DR archive structure or CRC")

    async def initialize_recovery_plans(self):
        """Initialize disaster recovery plans in Redis."""
        try:
            existing_plans = await redis_manager.get(self.recovery_plan_key)
            if not existing_plans:
                await redis_manager.set(
                    self.recovery_plan_key,
                    json.dumps(self.default_recovery_plans),
                    ex=2592000,  # 30 days
                )
                logger.info("Default disaster recovery plans initialized")
        except Exception as e:
            logger.error(f"Error initializing recovery plans: {e}")

    async def create_backup(
        self,
        backup_type: str = "full",
        components: list[str] | None = None,
        location_override: str | None = None,
    ) -> BackupResult:
        """
        Create a system backup.

        Args:
            backup_type: Type of backup ('full', 'incremental', 'config_only', etc.)
            components: Specific components to back up (if None, uses defaults)
            location_override: Specific location for backup storage

        Returns:
            BackupResult containing backup information
        """
        start_time = datetime.now(UTC).replace(tzinfo=None)
        backup_id = f"backup_{int(start_time.timestamp())}_{os.urandom(4).hex()}"
        try:
            destination = self.durable_destination
            local_allowed = self._allow_local_backup()
            if not destination and not local_allowed:
                raise ValueError("DR requires a durable backup destination")
            if location_override and not local_allowed:
                raise ValueError("Local override requires explicit non-production permission")
            if components is None:
                components = {"config_only": ["configuration"], "data_only": ["database", "user_data"]}.get(
                    backup_type, list(self.critical_components))
            if any(comp not in self.critical_components for comp in components):
                raise ValueError("Unknown backup component")
            # বাংলা: requested component-এর বাস্তব files archive builder-এই যাচাই হয়।
            with tempfile.TemporaryDirectory(prefix="dr-backup-", dir=self._private_staging()) as work:
                backup_path = str(Path(work) / f"{backup_id}.zip")
                await self._create_backup_archive(backup_path, components)
                self._validate_archive(backup_path)
                key = self._encryption_key()
                if key:
                    from cryptography.fernet import Fernet
                    if os.path.getsize(backup_path) > self._artifact_limit():
                        raise ValueError("DR artifact exceeds size limit")
                    encrypted_path = backup_path + ".enc"
                    Path(encrypted_path).write_bytes(Fernet(key).encrypt(Path(backup_path).read_bytes()))
                    backup_path = encrypted_path
                verification_hash = await self._generate_file_hash(backup_path)
                size_bytes = os.path.getsize(backup_path)
                if size_bytes > self._artifact_limit():
                    raise ValueError("DR artifact exceeds size limit")
                if destination and not location_override:
                    remote_key = "/".join(filter(None, [destination["prefix"], Path(backup_path).name]))
                    client = self._storage_client(destination)
                    await self._transfer(client, "upload_file", backup_path, remote_key)
                    location = f"{destination['scheme']}://{destination['bucket']}/{remote_key}"
                    verified = await self._materialize_durable_artifact(location, verification_hash, backup_id)
                    Path(verified).unlink()
                else:
                    logger.warning("DR explicit non-production local backup; NOT disaster-durable")
                    local = Path(location_override or getattr(settings, "BACKUP_LOCATION", "/backups/"))
                    local.mkdir(parents=True, exist_ok=True)
                    target = local / Path(backup_path).name
                    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as output, open(backup_path, "rb") as source:
                        shutil.copyfileobj(source, output)
                    location = str(target)
                result = BackupResult(backup_id, start_time, size_bytes, location, "success",
                                      verification_hash, components, (datetime.now(UTC).replace(tzinfo=None) - start_time).total_seconds())
                if destination and not location_override:
                    await self._publish_backup_metadata(result, work)
            await self._store_backup_result(result)
            await self._update_system_state({"last_backup": start_time.isoformat(), "backup_size": size_bytes,
                                             "backup_location": location})
            return result
        except Exception as exc:
            # বাংলা: provider/path/key/rawexception-এ secret থাকতে পারে; typeমাত্র লগ।
            logger.error(f"DR backup failed ({type(exc).__name__})")
            result = BackupResult(backup_id, start_time, 0, "", "failed", "", [],
                                  (datetime.now(UTC).replace(tzinfo=None) - start_time).total_seconds())
            await self._store_backup_result(result)
            return result

    async def restore_from_backup(
        self,
        backup_id: str,
        recovery_plan: str = "full_restoration",
        components: list[str] | None = None,
    ) -> RecoveryResult:
        """
        Restore system from a backup using a specific recovery plan.

        Args:
            backup_id: ID of the backup to restore from
            recovery_plan: Name of the recovery plan to use
            components: Specific components to restore (overrides plan if provided)

        Returns:
            RecoveryResult containing restoration information
        """
        start_time = datetime.now(UTC).replace(tzinfo=None)

        materialized = None
        try:
            recovery_id = f"recovery_{int(start_time.timestamp())}_{os.urandom(4).hex()}"

            # Get backup information
            backup_info = await self._get_backup_info(backup_id)
            if not backup_info:
                raise ValueError(f"Backup {backup_id} not found")

            logger.info(f"Starting recovery {recovery_id} from backup {backup_id}")

            # Determine components to restore
            if components is not None:
                restore_components = components
            else:
                plans = await self._get_recovery_plans()
                plan_info = plans.get(recovery_plan)
                if plan_info:
                    restore_components = plan_info["components"]
                else:
                    raise ValueError("Unknown DR recovery plan")

            # Validate components exist in backup
            available_components = backup_info.get("components_backed_up", [])
            valid_components = [comp for comp in restore_components if comp in available_components]

            if not restore_components or len(valid_components) != len(restore_components):
                raise ValueError("Requested recovery components unavailable")
            materialized = await self._materialize_durable_artifact(
                backup_info["location"], backup_info.get("verification_hash"), backup_id, backup_info["size_bytes"])

            # Restore components in priority order
            restored_components = []
            for component in self.recovery_priority_order:
                if component in valid_components:
                    success = await self._restore_component(component, materialized)
                    if success:
                        restored_components.append(component)

            # Record recovery completion
            duration = (datetime.now(UTC).replace(tzinfo=None) - start_time).total_seconds()

            recovery_result = RecoveryResult(
                recovery_id=recovery_id,
                timestamp=start_time,
                backup_id=backup_id,
                status="success"
                if len(restored_components) == len(valid_components)
                else "partial" if restored_components else "failed",
                recovered_components=restored_components,
                duration_seconds=duration,
                notes=f"Restored {len(restored_components)} of {len(valid_components)} components",
            )

            # Store recovery result in history
            await self._store_recovery_result(recovery_result)

            # বাংলা: কোনো file ফেরত না এলে last_recovery সফল বলে advance নয়।
            if restored_components:
                await self._update_system_state(
                    {"last_recovery": start_time.isoformat(), "recovery_id": recovery_id,
                     "recovered_components": restored_components}
                )

            logger.info(
                f"Recovery completed: {recovery_id}, restored {len(restored_components)} components"
            )
            return recovery_result

        except Exception as e:
            logger.error(f"DR recovery failed ({type(e).__name__})")
            duration = (datetime.now(UTC).replace(tzinfo=None) - start_time).total_seconds()

            recovery_result = RecoveryResult(
                recovery_id=f"recovery_{int(start_time.timestamp())}_failed",
                timestamp=start_time,
                backup_id=backup_id,
                status="failed",
                recovered_components=[],
                duration_seconds=duration,
                notes=f"Recovery failed ({type(e).__name__})",
            )

            await self._store_recovery_result(recovery_result)
            return recovery_result
        finally:
            if materialized is not None:
                Path(materialized).unlink(missing_ok=True)

    async def _create_backup_archive(self, archive_path: str, components: list[str]) -> int:
        """বাংলা: প্রত্যেক configured root-এর index রাখি; file/dir ও multiroot হারাবে না।"""
        manifest = {}
        os.makedirs(os.path.dirname(archive_path), exist_ok=True)
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for component in components:
                # বাংলা: SQL dump বলে live DB bytes copy করা মিথ্যা নিশ্চয়তা; native DB job পৃথক।
                if self.critical_components[component].get("backup_method", "file_copy") not in {"archive", "file_copy"}:
                    raise ValueError("DR component requires a native backup adapter")
                roots = {}
                for index, raw in enumerate(self.critical_components[component]["paths"]):
                    if not raw or "://" in raw:
                        continue
                    root = Path(raw)
                    if any(parent.is_symlink() for parent in [root, *root.parents]):
                        raise ValueError("Symlink backup source refused")
                    if not root.exists():
                        continue
                    if root == Path(archive_path) or root in Path(archive_path).parents:
                        raise ValueError("DR archive cannot include its staging directory")
                    files = [root] if root.is_file() else sorted(root.rglob("*"))
                    written = 0
                    for source in files:
                        if source.is_symlink():
                            raise ValueError("Symlink backup source refused")
                        if source.is_dir():
                            continue
                        if not source.is_file():
                            raise ValueError("Non-regular backup source")
                        relative = source.name if root.is_file() else source.relative_to(root).as_posix()
                        self._archive_parts(relative)
                        archive.write(source, f"{component}/{index}/{relative}")
                        written += 1
                    if written:
                        roots[str(index)] = "file" if root.is_file() else "directory"
                if not roots:
                    raise ValueError("No supported files for requested backup component")
                manifest[component] = roots
            if not manifest:
                raise ValueError("Empty backup refused")
            archive.writestr("dr-manifest.json", json.dumps({"version": 1, "components": manifest}))
        return os.path.getsize(archive_path)

    async def _restore_component(self, component: str, backup_path: str) -> bool:
        """বাংলা: সব target preflight-এর পরে wrapper ছাড়া private atomic-file publish।"""
        try:
            info = self.critical_components[component]
            if info["restore_method"] not in {"file_copy", "extract"}:
                # বাংলা: skip/sql_restore কখনো file-copy success হিসেবে গণনা নয়।
                return False
            self._validate_archive(backup_path)
            with zipfile.ZipFile(backup_path) as archive:
                manifest = json.loads(archive.read("dr-manifest.json"))
                if manifest.get("version") != 1:
                    raise ValueError("Unsupported DR manifest")
                roots = manifest["components"][component]
                targets = []
                for member in archive.infolist():
                    parts = self._archive_parts(member.filename)
                    if parts[0] != component or member.is_dir():
                        continue
                    if len(parts) < 3 or parts[1] not in roots or not parts[1].isdigit():
                        raise ValueError("Invalid DR root mapping")
                    raw = info["paths"][int(parts[1])]
                    if not raw or "://" in raw:
                        raise ValueError("Unsupported restore target")
                    root = Path(raw).absolute()
                    kind = roots[parts[1]]
                    if kind == "file" and (len(parts) != 3 or root.is_dir()):
                        raise ValueError("Invalid DR file target")
                    if kind not in {"file", "directory"}:
                        raise ValueError("Invalid DR root kind")
                    target = root if kind == "file" else root.joinpath(*parts[2:])
                    if any(parent.is_symlink() for parent in [target, *target.parents]):
                        raise ValueError("Symlink restore target refused")
                    if target.is_dir() or any(parent.exists() and not parent.is_dir() for parent in target.parents):
                        raise ValueError("DR target conflict")
                    targets.append((member, target))
                if not targets or len({target for _, target in targets}) != len(targets):
                    raise ValueError("Empty or conflicting DR component")
                for member, target in targets:
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    fd, temp = tempfile.mkstemp(prefix=".dr-", dir=target.parent)
                    try:
                        with os.fdopen(fd, "wb") as output, archive.open(member) as source:
                            shutil.copyfileobj(source, output)
                        os.chmod(temp, 0o700 if (member.external_attr >> 16) & 0o111 else 0o600)
                        os.replace(temp, target)
                    finally:
                        Path(temp).unlink(missing_ok=True)
            return True
        except Exception as exc:
            logger.error(f"DR component restore failed ({type(exc).__name__})")
            return False

    async def _generate_file_hash(self, file_path: str) -> str:
        """Generate SHA-256 hash for file verification."""
        try:
            sha256_hash = hashlib.sha256()
            with open(file_path, "rb") as f:
                # Read file in chunks to handle large files
                for byte_block in iter(lambda: f.read(4096), b""):
                    sha256_hash.update(byte_block)
            return sha256_hash.hexdigest()
        except Exception as e:
            logger.error(f"DR hash failed ({type(e).__name__})")
            raise

    @staticmethod
    def _backup_payload(result: BackupResult) -> dict[str, Any]:
        payload = asdict(result)
        payload["timestamp"] = result.timestamp.isoformat()
        return payload

    async def _publish_backup_metadata(self, result: BackupResult, work: str) -> None:
        """বাংলা: Redis হারালেও backup_id দিয়ে trusted configured bucket থেকে recovery সম্ভব।"""
        destination = self.durable_destination
        client = self._storage_client(destination)
        key = "/".join(filter(None, [destination["prefix"], result.backup_id + ".json"]))
        path = Path(work) / "metadata.json"
        data = json.dumps(self._backup_payload(result), sort_keys=True).encode()
        path.write_bytes(data)
        await self._transfer(client, "upload_file", str(path), key)
        await self._transfer(client, "download_file", key, str(path))
        if path.read_bytes() != data:
            raise RuntimeError("DR metadata read-back mismatch")

    async def _load_durable_backup_info(self, backup_id: str) -> dict[str, Any] | None:
        if not self.durable_destination or not re.fullmatch(r"backup_[0-9]+_[a-f0-9]{8}", backup_id):
            return None
        try:
            destination = self.durable_destination
            key = "/".join(filter(None, [destination["prefix"], backup_id + ".json"]))
            with tempfile.TemporaryDirectory(prefix="dr-catalog-", dir=self._private_staging()) as work:
                path = Path(work) / "metadata.json"
                await self._transfer(self._storage_client(destination), "download_file", key, str(path))
                if path.stat().st_size > self._artifact_limit():
                    raise ValueError("DR metadata exceeds limit")
                info = json.loads(path.read_bytes())
            base = f"{destination['scheme']}://{destination['bucket']}/"
            artifact = base + "/".join(filter(None, [destination["prefix"], backup_id + ".zip"]))
            if (info.get("backup_id") != backup_id or info.get("status") != "success"
                    or info.get("location") not in {artifact, artifact + ".enc"}
                    or not re.fullmatch(r"[a-f0-9]{64}", info.get("verification_hash", ""))
                    or type(info.get("size_bytes")) is not int or info["size_bytes"] <= 0
                    or not isinstance(info.get("components_backed_up"), list)):
                raise ValueError("Invalid DR catalog record")
            return info
        except Exception as exc:
            logger.error(f"DR catalog unavailable ({type(exc).__name__})")
            return None

    async def _store_backup_result(self, result: BackupResult):
        """Store backup result in Redis."""
        try:
            result_data = self._backup_payload(result)

            # Get existing backups
            existing_backups = await redis_manager.get(self.backup_history_key)
            if existing_backups:
                backups_list = json.loads(existing_backups)
            else:
                backups_list = []

            # Add new backup
            backups_list.append(result_data)

            # Keep only the last N backups
            max_backups = 50
            if len(backups_list) > max_backups:
                backups_list = backups_list[-max_backups:]

            await redis_manager.set(
                self.backup_history_key,
                json.dumps(backups_list),
                ex=2592000,  # 30 days
            )
        except Exception as e:
            logger.error(f"Error storing backup result: {e}")

    async def _store_recovery_result(self, result: RecoveryResult):
        """Store recovery result in Redis."""
        try:
            result_data = {
                "recovery_id": result.recovery_id,
                "timestamp": result.timestamp.isoformat(),
                "backup_id": result.backup_id,
                "status": result.status,
                "recovered_components": result.recovered_components,
                "duration_seconds": result.duration_seconds,
                "notes": result.notes,
            }

            # Get existing recoveries
            existing_recoveries = await redis_manager.get(self.recovery_history_key)
            if existing_recoveries:
                recoveries_list = json.loads(existing_recoveries)
            else:
                recoveries_list = []

            # Add new recovery
            recoveries_list.append(result_data)

            # Keep only the last N recoveries
            max_recoveries = 50
            if len(recoveries_list) > max_recoveries:
                recoveries_list = recoveries_list[-max_recoveries:]

            await redis_manager.set(
                self.recovery_history_key,
                json.dumps(recoveries_list),
                ex=2592000,  # 30 days
            )
        except Exception as e:
            logger.error(f"Error storing recovery result: {e}")

    async def _get_backup_info(self, backup_id: str) -> dict[str, Any] | None:
        """বাংলা: fast Redis history; cache-loss-এ durable catalog fallback।"""
        try:
            existing = await redis_manager.get(self.backup_history_key)
            for info in json.loads(existing or "[]"):
                if info["backup_id"] == backup_id:
                    return info
        except Exception as exc:
            logger.warning(f"DR cache unavailable ({type(exc).__name__})")
        return await self._load_durable_backup_info(backup_id)

    async def _get_recovery_plans(self) -> dict[str, Any]:
        """Get current recovery plans."""
        try:
            plans_json = await redis_manager.get(self.recovery_plan_key)
            if plans_json:
                return json.loads(plans_json)
            else:
                return self.default_recovery_plans
        except Exception as e:
            logger.error(f"Error getting recovery plans: {e}")
            return self.default_recovery_plans

    async def _update_system_state(self, state_updates: dict[str, Any]):
        """Update system state with recovery-related information."""
        try:
            # Get current state
            current_state = await redis_manager.get(self.system_state_key)
            if current_state:
                state = json.loads(current_state)
            else:
                state = {}

            # Update with new information
            state.update(state_updates)
            state["last_updated"] = datetime.now(UTC).replace(tzinfo=None).isoformat()

            await redis_manager.set(
                self.system_state_key,
                json.dumps(state),
                ex=86400,  # 24 hours
            )
        except Exception as e:
            logger.error(f"Error updating system state: {e}")

    async def get_backup_schedule_recommendations(self) -> dict[str, Any]:
        """
        Generate recommendations for backup scheduling based on system usage.

        Returns:
            Dictionary with backup schedule recommendations
        """
        try:
            # Analyze system state and usage patterns to recommend backup schedule
            system_state = await redis_manager.get(self.system_state_key)
            if system_state:
                state = json.loads(system_state)
            else:
                state = {}

            # Default recommendations
            recommendations = {
                "full_backup_frequency": "daily",
                "incremental_backup_frequency": "hourly",
                "retention_period_days": 30,
                "offsite_replication": True,
                "backup_windows": ["02:00-04:00", "14:00-16:00"],  # Low usage times
                "critical_components_schedule": {
                    "configuration": "every_change",
                    "database": "hourly",
                    "user_data": "daily",
                },
            }

            # Adjust based on system characteristics
            if state.get("high_transaction_volume"):
                recommendations["incremental_backup_frequency"] = "every_15_minutes"

            if state.get("regulatory_requirements", {}).get("strict_data_retention"):
                recommendations["retention_period_days"] = 90

            return recommendations

        except Exception as e:
            logger.error(f"Error generating backup schedule recommendations: {e}")
            return {
                "full_backup_frequency": "daily",
                "incremental_backup_frequency": "hourly",
                "retention_period": 30,
                "offsite_replication": True,
            }

    async def verify_backup_integrity(self, backup_id: str) -> dict[str, Any]:
        """
        Verify the integrity of a backup.

        Args:
            backup_id: ID of the backup to verify

        Returns:
            Dictionary with verification results
        """
        materialized = None
        try:
            info = await self._get_backup_info(backup_id)
            if not info:
                return {"backup_id": backup_id, "status": "not_found"}
            materialized = await self._materialize_durable_artifact(
                info["location"], info.get("verification_hash"), backup_id, info["size_bytes"])
            with zipfile.ZipFile(materialized) as archive:
                count = len(archive.namelist())
            return {"backup_id": backup_id, "status": "verified", "hash_match": True,
                    "structure_valid": True, "file_count": count, "size_match": True,
                    "timestamp": datetime.now(UTC).replace(tzinfo=None).isoformat()}
        except Exception as exc:
            logger.error(f"DR verification failed ({type(exc).__name__})")
            return {"backup_id": backup_id, "status": "corrupted", "hash_match": False,
                    "structure_valid": False, "size_match": False}
        finally:
            if materialized is not None:
                Path(materialized).unlink(missing_ok=True)


# Global instance
disaster_recovery_agent = DisasterRecoveryAgent()

# Initialize recovery plan on module load — শুধুমাত্র একটা event loop চলমান থাকলেই টাস্ক শিডিউল করা হয়;
# বাংলা: import-time-এ event loop না থাকলে RuntimeError এড়ানো হয়, আর টাস্কের রেফারেন্স ট্র্যাক করে
# রাখা হয় যাতে GC হয়ে মাঝপথে বাতিল না হয়ে যায় (RUF006)।
try:
    track_task(
        asyncio.get_running_loop().create_task(disaster_recovery_agent.initialize_recovery_plans())
    )
except RuntimeError:
    logger.debug(
        "No running event loop at import time; skipping eager recovery plan init "
        "(call initialize_recovery_plans() explicitly during app startup instead)."
    )

"""Pure fail-closed policy model. No permission-changing or I/O operations.

A later, separately tested executor must enforce decisions on actual file
services and revalidate real mounts. The 0.2.0 runtime cannot enable writes.
"""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
from typing import Optional
from uuid import uuid4
import math
from inventory import normalize_uuid


class Mode(str, Enum):
    OFFLINE = "offline"
    READ_ONLY = "read_only"
    RECOVERING = "recovering"
    READ_WRITE = "read_write"


@dataclass(frozen=True)
class Space:
    total_bytes: int
    available_bytes: int
    measured_at: float  # runtime monotonic seconds

    def valid(self, now: float, max_age: float) -> bool:
        return (
            type(self.total_bytes) is int and type(self.available_bytes) is int
            and self.total_bytes > 0 and 0 <= self.available_bytes <= self.total_bytes
            and math.isfinite(self.measured_at)
            and 0 <= now - self.measured_at <= max_age
        )


@dataclass(frozen=True)
class Drive:
    uuid: str
    physical_key: str
    mount_key: str  # future mount observer: identity + mount generation
    present: bool
    identity_verified: bool
    mount_verified: bool
    readable: bool
    fs_healthy: bool
    smart_ok: Optional[bool]
    power_state: str  # active / standby / unknown; standby itself not a failure
    space: Optional[Space]
    backup_writable: bool = False


@dataclass(frozen=True)
class Observation:
    source: Drive
    backup: Drive
    observed_at: float  # runtime monotonic seconds
    monitor_ok: bool = True


@dataclass(frozen=True)
class Policy:
    max_observation_age: float = 32 * 60
    max_space_age: float = 26 * 3600
    max_backup_age: float = 26 * 3600
    min_free_fraction: float = 0.05
    min_free_bytes: int = 1024**3


@dataclass(frozen=True)
class Decision:
    mode: Mode
    reasons: tuple[str, ...]

    @property
    def allow_client_writes(self) -> bool:
        return self.mode == Mode.READ_WRITE

    @property
    def allow_client_reads(self) -> bool:
        return self.mode != Mode.OFFLINE


@dataclass(frozen=True)
class Ticket:
    token: str
    binding: tuple[str, ...]


class Gate:
    """One in-memory safety gate. Fresh verified backup required after restart/fault.

    Monotonic time avoids wall-clock jumps. A ticket is single-use, invalidated
    by a fault, changed mount generation, failed backup, or recovery. A ticket
    is only granted while passive prerequisites are healthy. A production
    executor must re-observe and serialize all actions; this is a policy model.
    """
    def __init__(self, source_uuid: str, backup_uuid: str, policy: Policy = Policy()):
        self.source_uuid = normalize_uuid(source_uuid)
        self.backup_uuid = normalize_uuid(backup_uuid)
        self.policy = policy
        self.observation: Optional[Observation] = None
        self.binding: Optional[tuple[str, ...]] = None
        self.ticket: Optional[Ticket] = None
        self.last_verified: Optional[float] = None
        self.fault_reason: Optional[str] = None

    def _invalidate(self, reason: str) -> None:
        self.ticket = None
        self.last_verified = None
        self.fault_reason = reason

    def _drive_reasons(self, drive: Drive, expected: Optional[str],
                       name: str, now: float) -> list[str]:
        reasons = []
        if not expected or normalize_uuid(drive.uuid) != expected or not drive.identity_verified:
            reasons.append(f"{name}_identity")
        if not drive.present or not drive.physical_key:
            reasons.append(f"{name}_missing")
        if not drive.mount_verified or not drive.mount_key:
            reasons.append(f"{name}_mount")
        if not drive.readable or not drive.fs_healthy:
            reasons.append(f"{name}_filesystem")
        if drive.smart_ok is not True:
            reasons.append(f"{name}_smart")
        if drive.space is None or not drive.space.valid(now, self.policy.max_space_age):
            reasons.append(f"{name}_space_unknown")
        elif drive.space.available_bytes < max(self.policy.min_free_bytes,
                drive.space.total_bytes * self.policy.min_free_fraction):
            reasons.append(f"{name}_space_low")
        if name == "backup" and not drive.backup_writable:
            reasons.append("backup_not_writable")
        return reasons

    def _prerequisites(self, now: float) -> tuple[bool, list[str]]:
        o = self.observation
        if o is None or not math.isfinite(now):
            return False, ["no_observation"]
        if not o.monitor_ok or not math.isfinite(o.observed_at) or not (
                0 <= now - o.observed_at <= self.policy.max_observation_age):
            return False, ["monitor_stale"]
        if not self.source_uuid or not self.backup_uuid or self.source_uuid == self.backup_uuid:
            return False, ["invalid_configuration"]
        reasons = self._drive_reasons(o.source, self.source_uuid, "source", now)
        readable = not any(r in reasons for r in (
            "source_identity", "source_missing", "source_mount", "source_filesystem"))
        reasons.extend(self._drive_reasons(o.backup, self.backup_uuid, "backup", now))
        if o.source.physical_key and o.source.physical_key == o.backup.physical_key:
            reasons.append("same_physical_disk")
            readable = False
        return readable, reasons

    def update(self, observation: Observation, now: float) -> Decision:
        if self.observation and observation.observed_at < self.observation.observed_at:
            self._invalidate("out_of_order_observation")
            self.observation = None
            self.binding = None
            return Decision(Mode.OFFLINE, ("out_of_order_observation",))
        self.observation = observation
        a, b = observation.source, observation.backup
        new_binding = (a.uuid, a.physical_key, a.mount_key, b.uuid, b.physical_key, b.mount_key)
        if new_binding != self.binding:
            self._invalidate("binding_changed")
            self.binding = new_binding
        return self.decision(now)

    def decision(self, now: float) -> Decision:
        readable, blockers = self._prerequisites(now)
        if blockers:
            self._invalidate(blockers[0])
            return Decision(Mode.READ_ONLY if readable else Mode.OFFLINE, tuple(blockers))
        if self.last_verified is not None and not (
                0 <= now - self.last_verified <= self.policy.max_backup_age):
            # Invalidate the write authorization, not a backup already running
            # against the same verified and healthy mounts.
            self.last_verified = None
            self.fault_reason = "backup_overdue"
        if self.last_verified is None:
            return Decision(Mode.RECOVERING, (self.fault_reason or "backup_not_verified",))
        return Decision(Mode.READ_WRITE, ())

    def begin_backup(self, now: float) -> Optional[Ticket]:
        self.decision(now)
        _, blockers = self._prerequisites(now)
        if blockers or self.ticket is not None or self.binding is None:
            return None
        self.ticket = Ticket(uuid4().hex, self.binding)
        return self.ticket

    def finish_backup(self, ticket: Ticket, now: float, *,
                      copy_ok: bool, verification_ok: bool) -> Decision:
        self.decision(now)
        if self.ticket is None or ticket != self.ticket or ticket.binding != self.binding:
            # Stale/unknown results must never grant writes.
            return self.decision(now)
        self.ticket = None
        _, blockers = self._prerequisites(now)
        if blockers or not copy_ok or not verification_ok:
            self._invalidate("backup_failed" if not copy_ok else "verification_failed")
        else:
            self.last_verified = now
            self.fault_reason = None
        return self.decision(now)

    def report_failure(self, now: float, reason: str = "backup_failed") -> Decision:
        self._invalidate(reason)
        return self.decision(now)

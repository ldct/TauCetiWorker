"""Personal notification thread IDs shared by workers of one credential; mute outcomes never cached.

A posted review subscribes the posting (personal) account to the PR's notification thread, so
each review would otherwise refill the operator's inbox. Muting needs the thread ID, which GitHub
only exposes through the account's notification list. A fleet of review workers sharing one
credential must not each page through that list: one bounded scan records every PR thread it saw,
and peers reuse those IDs for a day. Scans are also throttled per repository for a minute, even
when they fail or find nothing, so a missing thread cannot turn every review into three more reads.

Storage reuses the shared GitHub transport's credential-scoped directory, lock and atomic writes.
The file name is the credential fingerprint (host + token hash), never the token. A process lock
covers lookup and write so concurrent workers cannot stampede a cold cache. Unavailable storage,
an undeterminable credential, or TAUCETI_GITHUB_CACHE_BYPASS=1 fall back to an ephemeral cache:
the operation stays bounded, it is just not shared.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import subprocess
import time
from collections.abc import Iterator

from . import github_transport as transport

THREAD_TTL = 24 * 60 * 60
REFRESH_TTL = 60
MAX_ENTRIES = 2000
_MAX_BYTES = 2 * 1024 * 1024


def valid_thread_id(value: object) -> bool:
    """Only decimal IDs may become URL path components."""
    return type(value) in (str, int) and re.fullmatch(r"[0-9]{1,30}", str(value)) is not None


def _fresh(saved: object, ttl: int) -> bool:
    try:
        return type(saved) in (int, float) and math.isfinite(saved) and 0 <= time.time() - saved < ttl
    except OverflowError:
        return False


class ThreadCache:
    """PR number -> notification thread ID for one repository and one credential."""

    def __init__(self) -> None:
        self.threads: dict[str, dict] = {}
        self.refreshed: float | None = None
        self.dirty = False

    def get(self, pr: int) -> str | None:
        record = self.threads.get(str(pr))
        return record["id"] if record and _fresh(record["saved_at"], THREAD_TTL) else None

    def can_refresh(self) -> bool:
        return not _fresh(self.refreshed, REFRESH_TTL)

    def mark_refreshed(self) -> None:
        # Even empty/failed bounded scans are shared for a minute. A later review
        # can retry; an error must never cause another immediate scan here.
        self.refreshed = time.time()
        self.dirty = True

    def remember(self, pr: int, thread_id: str) -> None:
        self.threads[str(pr)] = {"id": thread_id, "saved_at": time.time()}
        self.dirty = True

    def evict(self, pr: int) -> None:
        self.threads.pop(str(pr), None)
        # A definitely stale ID permits the NEXT review to rediscover immediately.
        self.refreshed = None
        self.dirty = True

    def record(self) -> dict:
        fresh = sorted(
            ((pr, entry) for pr, entry in self.threads.items() if _fresh(entry["saved_at"], THREAD_TTL)),
            key=lambda item: item[1]["saved_at"],
        )[-MAX_ENTRIES:]
        return {"version": 1, "threads": dict(fresh), "refreshed": self.refreshed}


def _parse(raw: bytes) -> ThreadCache:
    cache = ThreadCache()
    try:
        record = json.loads(raw.decode())
    except (ValueError, RecursionError):
        return cache
    if not isinstance(record, dict) or record.get("version") != 1 or not isinstance(record.get("threads"), dict):
        return cache
    for pr, entry in record["threads"].items():
        if (
            re.fullmatch(r"[0-9]{1,20}", pr)
            and isinstance(entry, dict)
            and valid_thread_id(entry.get("id"))
            and _fresh(entry.get("saved_at"), THREAD_TTL)
        ):
            cache.threads[pr] = {"id": str(entry["id"]), "saved_at": entry["saved_at"]}
    if _fresh(record.get("refreshed"), REFRESH_TTL):
        cache.refreshed = record["refreshed"]
    return cache


def credential_scope() -> str | None:
    """The transport's credential fingerprint, resolving gh's stored login when no token is exported."""
    identity = transport.scope()
    if identity:
        return identity
    host = os.environ.get("GH_HOST", "github.com")
    try:
        stored = subprocess.run(
            [os.environ.get("TAUCETI_REAL_GH") or "gh", "auth", "token", "--hostname", host],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    token = (stored.stdout or "").strip() if stored.returncode == 0 else ""
    return transport.scope({"GH_TOKEN": token, "GH_HOST": host}) if token else None


@contextlib.contextmanager
def notification_threads(repo: str) -> Iterator[ThreadCache]:
    """Yield a locked persistent cache for `repo`, or an empty ephemeral fallback.

    Never catch/replay caller operations: in particular, a failed write must not
    accidentally be retried as part of falling back from a filesystem error.
    """
    identity = None if os.environ.get("TAUCETI_GITHUB_CACHE_BYPASS") == "1" else credential_scope()
    if not identity:
        yield ThreadCache()
        return
    digest = hashlib.sha256(repo.lower().encode()).hexdigest()
    path = transport.root() / "notifications" / identity / (digest + ".json")
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(transport.locked(path.with_suffix(".lock")))
            try:
                with open(path, "rb") as stream:
                    cache = _parse(stream.read(_MAX_BYTES))
            except FileNotFoundError:
                cache = ThreadCache()
        except OSError:
            yield ThreadCache()
            return
        try:
            yield cache
        finally:
            # A token may rotate while a read waits out a rate limit. Do not
            # persist its response under the old credential's fingerprint.
            if cache.dirty and transport.scope() in (None, identity):
                with contextlib.suppress(OSError):
                    transport.atomic(path, cache.record())

# webapp/packages/api/user-service/services/session_service.py
"""Server-side session store for Phase B auth.

A session is created after a successful OAuth exchange, identified by
an opaque random id stored in the ``gofannon_sid`` cookie. The session
document carries:

  - user identity (uid, display name, email)
  - provider type (so refresh/logout can dispatch correctly)
  - workspace memberships (refreshed every ~15 minutes)
  - is_site_admin flag (recomputed from allowlist on every refresh)

Sessions live in the ``user_sessions`` collection under the SHA-256 of
the cookie value (``session_doc_id``), never the value itself: whoever can
read the collection can't use what they read as a cookie. Sessions are never revoked
server-side at login time of another browser; concurrent sessions are
allowed. The user can end all of their sessions at once, and a site admin
can end all of anyone's (``delete_all_for_user``).

Expiry is a hard wall: the ``expires_at`` field is checked on every
access, and expired sessions are returned as "not authenticated" even
if the cookie hasn't been cleared on the client.

A session unused for ``session_idle_hours`` is refused the same way. Last
use is recorded only when the doc is written anyway, at the membership
refresh on the first request after ``workspace_refresh_minutes``, so it
can lag real use by up to that interval and a session can be refused
that much early.
"""
import asyncio
import hashlib
import logging
import secrets
from datetime import timedelta
from typing import List, Optional, Tuple

from fastapi import HTTPException

from auth import UserInfo, get_registry
from auth.base import Membership
from config import settings
from models.session import Session
from models.workspace import (
    WorkspaceMembership,
    make_personal_workspace_id,
)
from services.database_service import DatabaseService
from time_utils import naive_utc_now


logger = logging.getLogger(__name__)

_SESSIONS_COLLECTION = "user_sessions"
_COOKIE_NAME = "gofannon_sid"

# Most sessions one user's "end all sessions" reads; an int, because some
# backends' find() takes no None.
_USER_SESSIONS_CAP = 10000

# Sessions one sweep query reads; a sweep repeats it until fewer come back.
_SWEEP_BATCH = 500
_SWEEP_MAX_BATCHES = 20

_indexes_ensured = False


def _ensure_indexes(db) -> None:
    """Create the indexes session queries need. Idempotent."""
    global _indexes_ensured
    if _indexes_ensured:
        return
    # Ending all of a user's sessions: {"userUid": uid}.
    db.ensure_index(_SESSIONS_COLLECTION, ["userUid"], index_name="by_user_uid")
    # The sweep: {"expiresAt": {"$lt": now}} and {"lastUsedAt": {"$lt": cutoff}}.
    db.ensure_index(_SESSIONS_COLLECTION, ["expiresAt"], index_name="by_expires_at")
    db.ensure_index(_SESSIONS_COLLECTION, ["lastUsedAt"], index_name="by_last_used_at")
    _indexes_ensured = True


class SessionService:
    """CRUD over session docs plus helpers for creating + refreshing."""

    def __init__(self, db: DatabaseService):
        self.db = db
        auth_cfg = settings.AUTH_CONFIG or {}
        self._ttl_hours: int = auth_cfg.get("session_ttl_hours", 24)
        self._refresh_minutes: int = auth_cfg.get("workspace_refresh_minutes", 15)
        idle_hours = float(auth_cfg.get("session_idle_hours", 8) or 0)
        # Last use is only as fresh as the last refresh, so an idle limit
        # at or under the refresh interval would refuse sessions in use.
        self._idle: Optional[timedelta] = (
            max(timedelta(hours=idle_hours), timedelta(minutes=2 * self._refresh_minutes))
            if idle_hours > 0 else None)
        self._site_admins: List[str] = list(auth_cfg.get("site_admins") or [])

    # --- Cookie name ------------------------------------------------------

    @staticmethod
    def cookie_name() -> str:
        return _COOKIE_NAME

    # --- Session lifecycle ------------------------------------------------

    async def create_from_login(
        self,
        user_info: UserInfo,
        provider_memberships: List[Membership],
        is_site_admin: bool,
    ) -> Tuple[Session, str]:
        """Create and persist a new session after a successful login.
        Returns the session and the value for the cookie, which is not
        stored anywhere.

        Auto-prepends the personal workspace to the provider's
        memberships. The caller should already have run
        ``AuthProvider.evaluate_login`` and only invoke this on allow.
        """
        sid = _new_session_id()
        doc_id = session_doc_id(sid)
        now = naive_utc_now()
        expires = now + timedelta(hours=self._ttl_hours)

        workspaces = _to_workspace_memberships(
            user_info, provider_memberships
        )

        session = Session(
            id=doc_id,
            user_uid=user_info.uid,
            provider_type=user_info.provider_type,
            display_name=user_info.display_name,
            email=user_info.email,
            workspaces=workspaces,
            is_site_admin=is_site_admin,
            created_at=now,
            updated_at=now,
            expires_at=expires,
            last_refresh_at=now,
            last_used_at=now,
        )
        await asyncio.to_thread(
            self.db.save,
            _SESSIONS_COLLECTION,
            doc_id,
            session.model_dump(by_alias=True, mode="json"),
        )
        return session, sid

    async def get_by_id(self, sid: Optional[str]) -> Optional[Session]:
        """Look up a session by cookie value. Returns None for missing,
        expired, or malformed sessions — never raises.

        Expired sessions are also deleted as a best-effort cleanup.

        Every request makes this lookup (the observability middleware,
        get_current_user, /auth/me), and the database client blocks, so it
        runs on a worker thread rather than holding the event loop.
        """
        return await asyncio.to_thread(self.get_by_id_sync, sid)

    def get_by_id_sync(self, sid: Optional[str]) -> Optional[Session]:
        if not sid:
            return None
        doc_id = session_doc_id(sid)
        try:
            doc = self.db.get(_SESSIONS_COLLECTION, doc_id)
        except HTTPException as e:
            if e.status_code == 404:
                return None
            raise

        try:
            session = Session(**doc)
        except Exception:
            # Corrupt doc — treat as missing and evict.
            try:
                self.db.delete(_SESSIONS_COLLECTION, doc_id)
            except Exception:
                pass
            return None

        if session.expires_at <= naive_utc_now() or self.is_idle(session):
            # Best-effort eviction; ignore errors.
            try:
                self.db.delete(_SESSIONS_COLLECTION, doc_id)
            except Exception:
                pass
            return None

        return session

    async def set_viewing_as_user(self, session: Session, on: bool) -> Session:
        """Switch viewing as a regular user. Only a site admin may switch it
        on; anyone may switch it off."""
        if on and not session.is_site_admin:
            raise HTTPException(status_code=403, detail="Only site admins can view as a regular user")
        session.viewing_as_user = on
        session.updated_at = naive_utc_now()
        session.last_used_at = session.updated_at
        await asyncio.to_thread(self.db.save, _SESSIONS_COLLECTION, session.id,
                                session.model_dump(by_alias=True, mode="json"))
        return session

    async def delete(self, sid: Optional[str]) -> None:
        """Log out / delete a session, by its cookie value. Safe on missing sessions."""
        if not sid:
            return
        await self._delete_doc(session_doc_id(sid))

    async def delete_all_for_user(self, uid: str) -> int:
        """End every session of ``uid``, wherever it was signed in. Returns
        how many were deleted."""
        return await asyncio.to_thread(self._delete_all_for_user_sync, uid)

    def _delete_all_for_user_sync(self, uid: str) -> int:
        _ensure_indexes(self.db)
        docs = self.db.find(_SESSIONS_COLLECTION, {"userUid": uid},
                            fields=["_id", "userUid"], limit=_USER_SESSIONS_CAP)
        ids = [d["_id"] for d in docs if d.get("_id") and d.get("userUid") == uid]
        deleted = 0
        # A membership refresh saving one of them at the same moment makes
        # its delete conflict; the retry deletes the new revision.
        for _ in range(3):
            if not ids:
                break
            results = self.db.delete_many(_SESSIONS_COLLECTION, ids)
            deleted += sum(1 for r in results if r.get("ok"))
            ids = [r["id"] for r in results if not r.get("ok") and r.get("id")]
        if ids:
            logger.warning("%d sessions of %s could not be deleted", len(ids), uid)
        return deleted

    def sweep_sync(self) -> int:
        """Delete sessions past their lifetime or idle limit, which would be
        refused if presented, so ones never presented again don't pile up.
        Returns how many were deleted.

        Every API worker runs this. It is safe to: each query reads only
        what an index finds, a session is checked again before it is
        deleted, and one already deleted by another worker counts as gone.
        """
        _ensure_indexes(self.db)
        now = naive_utc_now()
        # Stored timestamps are naive UTC ISO strings, which sort as times.
        selectors = [{"expiresAt": {"$lt": now.isoformat()}}]
        if self._idle is not None:
            selectors.append({"lastUsedAt": {"$lt": (now - self._idle).isoformat()}})
        deleted = 0
        for selector in selectors:
            for _ in range(_SWEEP_MAX_BATCHES):
                docs = self.db.find(_SESSIONS_COLLECTION, selector, limit=_SWEEP_BATCH)
                ids = [d["_id"] for d in docs if d.get("_id") and self._ended(d, now)]
                if ids:
                    deleted += sum(1 for r in self.db.delete_many(_SESSIONS_COLLECTION, ids)
                                   if r.get("ok"))
                if len(docs) < _SWEEP_BATCH or not ids:
                    break
        return deleted

    def _ended(self, doc: dict, now) -> bool:
        """Whether get_by_id would refuse this session doc."""
        try:
            session = Session(**doc)
        except Exception:
            return True
        return session.expires_at <= now or self.is_idle(session)

    async def _delete_doc(self, doc_id: str) -> None:
        try:
            await asyncio.to_thread(self.db.delete, _SESSIONS_COLLECTION, doc_id)
        except HTTPException as e:
            if e.status_code == 404:
                return
            raise

    # --- Workspace refresh -----------------------------------------------

    async def refresh_workspaces(
        self, session: Session
    ) -> Tuple[Optional[Session], "RefreshDiff"]:
        """Re-query the provider for current memberships; update the session.

        It applies refresh_if_stale's rules first: a user banned since login,
        or one the provider would now refuse, loses the session (None).
        Otherwise calling this before every refresh interval would put
        those checks off for the session's whole life.

        Implements the soft-fail policy: when the provider returns an
        empty membership list AND the existing session has memberships,
        we assume the provider is down and keep the existing set. The
        only way to go from N memberships to 0 is for the provider to
        explicitly return 0 — but in ASF's case the LDAP client never
        distinguishes "no groups" from "query failed"; it signals via
        ``query_succeeded``, which the provider's
        ``get_workspace_memberships`` already uses (empty list on LDAP
        error). So from here, we just accept whatever the provider
        returns and compare.

        NB: refinement worth revisiting in B-1.1 — plumb the
        query_succeeded flag up to this level so "legitimately zero
        memberships after being removed from every PMC" can be
        distinguished from "LDAP is down."
        """
        registry = get_registry()
        provider = registry.get(session.provider_type)
        if provider is None:
            # Provider has been disabled since this session was created.
            # Don't touch memberships; this is effectively a no-op refresh.
            return session, RefreshDiff()

        user_info = UserInfo(
            provider_type=session.provider_type,
            external_id=session.user_uid.split(":", 1)[1],
            display_name=session.display_name,
            email=session.email,
        )
        refreshed = await provider.refresh_memberships(user_info)
        if refreshed is not None and (refreshed.banned or refreshed.refused):
            logger.warning("session for %s ended: %s since login", session.user_uid,
                           "banned" if refreshed.banned else "refused")
            await self._delete_doc(session.id)
            return None, RefreshDiff()
        if refreshed is not None:
            new_memberships = refreshed.memberships
        elif getattr(provider, "refreshes_without_user", False):
            # The provider couldn't tell just now: keep what the session has.
            return session, RefreshDiff()
        else:
            new_memberships = await provider.get_workspace_memberships(user_info)
        was_site_admin = session.is_site_admin
        now_site_admin = session.user_uid in self._site_admins

        new_workspaces = _to_workspace_memberships(user_info, new_memberships)
        diff = _compute_diff(session.workspaces, new_workspaces, was_site_admin, now_site_admin)

        session.workspaces = new_workspaces
        session.is_site_admin = now_site_admin
        session.updated_at = naive_utc_now()
        session.last_refresh_at = session.updated_at
        session.last_used_at = session.updated_at

        await asyncio.to_thread(
            self.db.save,
            _SESSIONS_COLLECTION,
            session.id,
            session.model_dump(by_alias=True, mode="json"),
        )
        return session, diff

    async def refresh_if_stale(self, session: Session) -> Optional[Session]:
        """Bring a session's memberships and site-admin flag up to date once
        they are older than ``workspace_refresh_minutes``; called on every
        authenticated request. Returns the session to use, or None when the
        user has been banned since login, or the provider would now refuse
        their login (the session is deleted).

        Only providers that can look memberships up without the user
        (``refresh_memberships``) take part; for the others, and when the
        lookup fails, the memberships stay as they are and the next try is
        a refresh interval later. A failure here never fails the request.
        """
        if not self.needs_refresh(session):
            return session
        provider = get_registry().get(session.provider_type)
        try:
            refreshed = None
            if provider is not None:
                user_info = UserInfo(
                    provider_type=session.provider_type,
                    external_id=session.user_uid.split(":", 1)[1],
                    display_name=session.display_name,
                    email=session.email,
                )
                refreshed = await provider.refresh_memberships(user_info)
            if refreshed is not None and (refreshed.banned or refreshed.refused):
                logger.warning("session for %s ended: %s since login", session.user_uid,
                               "banned" if refreshed.banned else "refused")
                await self._delete_doc(session.id)
                return None
            now = naive_utc_now()
            if refreshed is not None:
                session.workspaces = _to_workspace_memberships(user_info, refreshed.memberships)
                session.is_site_admin = session.user_uid in self._site_admins
                session.updated_at = now
            # Written at every refresh, whether or not anything changed: it
            # is also the record of last use the idle timeout reads.
            session.last_refresh_at = now
            session.last_used_at = now
            await asyncio.to_thread(
                self.db.save, _SESSIONS_COLLECTION, session.id,
                session.model_dump(by_alias=True, mode="json"))
        except HTTPException as e:
            if e.status_code == 409:
                # Another request refreshed it first: a page's requests
                # arrive together and the first save wins. Not a failure.
                logger.debug("session for %s was refreshed by another request", session.user_uid)
            else:
                logger.warning("session refresh for %s failed", session.user_uid, exc_info=True)
        except Exception:
            # The provider or database is down: use the session as it was.
            logger.warning("session refresh for %s failed", session.user_uid, exc_info=True)
        return session

    # --- Introspection ---------------------------------------------------

    def is_idle(self, session: Session) -> bool:
        """Unused for longer than ``session_idle_hours`` (never when 0)."""
        if self._idle is None:
            return False
        last_used = session.last_used_at or session.last_refresh_at
        return naive_utc_now() - last_used > self._idle

    def needs_refresh(self, session: Session) -> bool:
        """Whether the session's workspaces are stale enough to warrant a refresh."""
        age = naive_utc_now() - session.last_refresh_at
        return age > timedelta(minutes=self._refresh_minutes)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def session_doc_id(sid: str) -> str:
    """Where the session for cookie value ``sid`` is stored."""
    return hashlib.sha256(sid.encode("utf-8")).hexdigest()


def _new_session_id() -> str:
    """32 random bytes, url-safe base64-encoded. ~43 chars."""
    return secrets.token_urlsafe(32)


def _to_workspace_memberships(
    user_info: UserInfo, provider_memberships: List[Membership]
) -> List[WorkspaceMembership]:
    """Prepend the personal workspace and convert dataclasses -> models."""
    personal = WorkspaceMembership(
        workspace_id=make_personal_workspace_id(
            user_info.provider_type, user_info.external_id
        ),
        role="admin",  # always admin of your own personal workspace
        display_name="Personal",
        source="auto_personal",
    )
    rest = [
        WorkspaceMembership(
            workspace_id=m.workspace_id,
            role=m.role,  # type: ignore[arg-type]
            display_name=m.display_name,
            source=m.source,  # type: ignore[arg-type]
        )
        for m in provider_memberships
    ]
    return [personal] + rest


class RefreshDiff:
    """Lightweight struct for what changed across a refresh.

    Kept as a plain class (not pydantic) because it's used as a
    transient return value; serialized by the route handler into the
    public RefreshWorkspacesDiff model.
    """
    def __init__(
        self,
        added: Optional[List[str]] = None,
        removed: Optional[List[str]] = None,
        role_changes: Optional[List[str]] = None,
        site_admin_changed: bool = False,
    ):
        self.added = added or []
        self.removed = removed or []
        self.role_changes = role_changes or []
        self.site_admin_changed = site_admin_changed


def _compute_diff(
    old: List[WorkspaceMembership],
    new: List[WorkspaceMembership],
    was_site_admin: bool,
    is_site_admin: bool,
) -> RefreshDiff:
    old_ids = {w.workspace_id: w for w in old}
    new_ids = {w.workspace_id: w for w in new}
    added = sorted(set(new_ids) - set(old_ids))
    removed = sorted(set(old_ids) - set(new_ids))
    role_changes = sorted(
        wid for wid in set(old_ids) & set(new_ids)
        if old_ids[wid].role != new_ids[wid].role
    )
    return RefreshDiff(
        added=added,
        removed=removed,
        role_changes=role_changes,
        site_admin_changed=(was_site_admin != is_site_admin),
    )


def get_session_service(db: DatabaseService) -> SessionService:
    """Factory function; mirrors other *_service modules' convention."""
    return SessionService(db)


def user_from_session(session: Session) -> dict:
    """The user every route sees for a session. Viewing as a regular user
    takes site admin away here, the one place requests get it from."""
    viewing = bool(session.viewing_as_user)
    return {
        "uid": session.user_uid,
        "email": session.email,
        "name": session.display_name,
        "displayName": session.display_name,
        "provider_type": session.provider_type,
        "workspaces": [w.model_dump(by_alias=True) for w in session.workspaces],
        "is_site_admin": bool(session.is_site_admin) and not viewing,
        # Read by the uid allowlists (AGENT_EXEC_ALLOWED_UIDS, MEMORY_WRITERS),
        # which also stop applying.
        "viewing_as_user": viewing,
        "auth_mode": "session",
    }

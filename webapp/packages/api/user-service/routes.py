import asyncio
import copy
import json
import os
import traceback
import uuid
from typing import Optional, Dict, Any, List, Literal, Union

from fastapi.responses import StreamingResponse
from fastapi import APIRouter, Depends, Header, HTTPException, BackgroundTasks, Query, Request
from pydantic import BaseModel, Field, field_validator
from pydantic.config import ConfigDict

from config import settings
from auth.agent_exec import DENIED_DETAIL as AGENT_EXEC_DENIED_DETAIL, can_execute_agent_code
from auth.project_access import can_see_run, check_project, is_admin, pmc_projects
from services.agent_trace import Trace
from dependencies import (
    _execute_agent_code,
    build_agent_chain,
    deploy_agent,
    fetch_spec_content,
    get_agent_deployment,
    get_available_providers,
    get_async_db,
    get_db,
    get_logger,
    get_user_service_dep,
    list_deployments as list_deployments_logic,
    oauth2_scheme,
    process_chat,
    require_admin_access,
    run_deployed_agent as run_deployed_agent_logic,
    undeploy_agent,
    validate_output_against_schema,
)
from models.agent import (
    Agent,
    AgentSummary,
    CreateAgentRequest,
    DeployedApi,
    GenerateCodeRequest,
    GenerateCodeResponse,
    RunCodeRequest,
    RunCodeResponse,
    UpdateAgentRequest,
)
from models.chat import ChatRequest, ChatResponse, ProviderConfig
from models.demo import (
    CreateDemoAppRequest,
    DemoApp,
    GenerateDemoCodeRequest,
    GenerateDemoCodeResponse,
)
from models.data_store import (
    ClearNamespaceResponse,
    DataStoreRecord,
    NamespaceListResponse,
    NamespaceStats,
    SetRecordRequest,
)
from models.user import User, ApiKeys, PublicApiKeys, PublicUser
from services.database_service import DatabaseService
from services.data_store_service import (
    DataStoreService,
    get_data_store_service,
)
from services.mcp_client_service import McpClientService, get_mcp_client_service
from services.observability_service import (
    ObservabilityService,
    get_observability_service,
    get_request_user_id,
    get_sanitized_request_data,
)
from services.rate_limit import per_user, per_user_or_ip
from services.user_service import UserService
from time_utils import naive_utc_now


router = APIRouter()


async def _verify_session_cookie(request: Request, sid: str) -> Optional[dict]:
    """Check for a session cookie. Returns a user dict on success,
    None if no session could be resolved (so the caller falls back to the
    legacy Firebase path).

    The user dict shape matches what the rest of the code expects from
    Firebase's verify_id_token: at minimum ``uid`` and ``email``. We
    augment with session-specific fields (``workspaces``, ``is_site_admin``,
    ``provider_type``) so downstream code gated on auth can read
    them directly.
    """
    try:
        from services.session_service import get_session_service
    except Exception:
        return None
    from services.database_service import get_database_service
    db = get_database_service(settings)
    svc = get_session_service(db)
    session = await svc.get_by_id(sid)
    if not session:
        return None
    # Memberships and the site-admin flag were read at login; re-read them
    # once they are older than the refresh interval (FINDING-018).
    session = await svc.refresh_if_stale(session)
    if not session:
        return None
    from services.session_service import user_from_session
    user = user_from_session(session)
    request.state.user = user
    return user


async def _verify_firebase_token(request: Request, token: str):
    if not token:
        request.state.user = {"uid": "anonymous"}
        raise HTTPException(status_code=401, detail="Not authenticated")

    try:
        from firebase_admin import auth
    except Exception as exc:  # pragma: no cover - optional dependency
        request.state.user = {"uid": "auth-error"}
        raise HTTPException(status_code=500, detail=f"Authentication error: {exc}")

    try:
        decoded_token = auth.verify_id_token(token)
        decoded_token.setdefault("auth_mode", "firebase")
        request.state.user = decoded_token
        return decoded_token
    except auth.InvalidIdTokenError:
        request.state.user = {"uid": "invalid-token"}
        raise HTTPException(status_code=401, detail="Invalid authentication token")
    except Exception as exc:  # pragma: no cover - passthrough
        request.state.user = {"uid": "auth-error"}
        raise HTTPException(status_code=500, detail=f"Authentication error: {exc}")


async def get_current_user(request: Request, token: str = Depends(oauth2_scheme)):
    """
    Dependency to authenticate a request. Supports two modes:

      1. Session cookie (``gofannon_sid``) -- checked first.
      2. Legacy Firebase bearer token -- fallback when ``APP_ENV`` is
         ``firebase``.

    If neither is present, returns 401. There is no unauthenticated
    fallthrough; dev users get a session cookie through the dev_stub
    provider's picker page.

    Attaches the user object to request.state for observability.
    """
    # Short-circuit: ObservabilityMiddleware (PR #35 / ISSUE-014) resolves
    # the session cookie before any route runs so request logs can include
    # the authenticated user_id even on public endpoints. When that happened
    # this request, the session lookup has already been performed and the
    # user dict is exactly what _verify_session_cookie would return. Reuse
    # it instead of redoing the same DB roundtrip.
    existing = getattr(request.state, "user", None)
    if isinstance(existing, dict) and existing.get("auth_mode") == "session":
        return existing

    # 1) Session cookie
    sid = request.cookies.get("gofannon_sid")
    if sid:
        user = await _verify_session_cookie(request, sid)
        if user:
            return user
        # Cookie present but invalid/expired -- don't fall through to
        # Firebase with stale cookie. Return 401 so the client clears it.
        # ISSUE-010: emit X-Auth-Reason so the SPA distinguishes session
        # expiry from authz-denied for a better re-login UX.
        raise HTTPException(
            status_code=401,
            detail="Session expired or invalid",
            headers={"X-Auth-Reason": "session_expired"},
        )

    # 2) Legacy Firebase path
    if settings.APP_ENV == "firebase":
        return await _verify_firebase_token(request, token)

    # ISSUE-010: emit X-Auth-Reason for the SPA's expiry modal.
    raise HTTPException(
        status_code=401,
        detail="Not authenticated. Session cookie missing or invalid.",
        headers={"X-Auth-Reason": "not_authenticated"},
    )


def require_agent_exec(user: dict) -> None:
    """403 unless this user may run agent code (ISSUE-023)."""
    if not can_execute_agent_code(user):
        raise HTTPException(status_code=403, detail=AGENT_EXEC_DENIED_DETAIL)


async def get_agent_exec_user(user: dict = Depends(get_current_user)) -> dict:
    """``get_current_user`` for routes that run agent code."""
    require_agent_exec(user)
    return user


AUTHOR_DENIED_DETAIL = (
    "Writing and managing agents, pipelines, deployments and demo apps is "
    "limited to site administrators on this server."
)


CHAT_DENIED_DETAIL = "Chat is limited to those who may write agents on this server."


async def get_author_user(user: dict = Depends(get_current_user)) -> dict:
    """``get_current_user`` for routes that read or change agents, pipelines,
    deployments and demo apps. Same people as may run agent code
    (AGENT_EXEC_ALLOWED): authoring an agent is no use to someone who can't
    run it, and agent config can hold secrets."""
    if not can_execute_agent_code(user):
        raise HTTPException(status_code=403, detail=AUTHOR_DENIED_DETAIL)
    return user


# Rate limits for the routes below (services/rate_limit.py).
_run_start_limit = [per_user("run_start", get_agent_exec_user)]
_data_store_write_limit = [per_user("data_store_write", get_current_user)]


SPEND_DENIED_DETAIL = (
    "Your spend allowance and usage are set by site administrators. Ask one "
    "if you need more."
)


def _sessions_in_use() -> bool:
    """Whether people sign in through a provider (ASF OAuth), so a session
    says who is a site admin."""
    from auth import get_registry
    return get_registry().has_any()


async def require_admin_panel(
    request: Request,
    admin_password: Optional[str] = Header(default=None, alias="X-Admin-Password"),
) -> None:
    """The admin panel lists every user and sets anyone's allowance. Its
    password alone used to open it, signed in or not. Where people sign in,
    it is also for site admins only; the password stays as a second check."""
    if _sessions_in_use():
        user = await get_current_user(request, None)
        if not user.get("is_site_admin"):
            raise HTTPException(status_code=403, detail="The admin panel is for site administrators")
    require_admin_access(admin_password)


# Bounds guesses at the panel's password.
_admin_panel_limit = per_user_or_ip("admin_panel")


async def get_spend_admin_user(user: dict = Depends(get_current_user)) -> dict:
    """``get_current_user`` for the /users/me routes that change the spend
    allowance or usage. The allowance is the only cap on LLM spend, so a
    user who could set it could spend without limit. Usage is recorded by
    the LLM service itself, not through these routes."""
    if not user.get("is_site_admin"):
        raise HTTPException(status_code=403, detail=SPEND_DENIED_DETAIL)
    return user


class ListMcpToolsRequest(BaseModel):
    mcp_url: str
    auth_token: Optional[str] = None


MAX_CLIENT_LOG_METADATA = 8192


class ClientLogPayload(BaseModel):
    """An event from the browser. Anyone can send one, signed in or not (a
    failed login is logged before there is a session), so it is bounded and
    marked as the client's: its event type is stored as "client:<type>" and
    can't pose as a server event."""
    eventType: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
    message: str = Field(..., max_length=2000)
    level: Literal["DEBUG", "INFO", "WARN", "WARNING", "ERROR"] = "INFO"
    metadata: Optional[Dict[str, Any]] = None

    @field_validator("metadata")
    @classmethod
    def _small_metadata(cls, v):
        if v is not None and len(json.dumps(v, default=str)) > MAX_CLIENT_LOG_METADATA:
            raise ValueError(f"metadata is over {MAX_CLIENT_LOG_METADATA} bytes")
        return v


class FetchSpecRequest(BaseModel):
    url: str


class UpdateMonthlyAllowanceRequest(BaseModel):
    monthly_allowance: float = Field(..., alias="monthlyAllowance")

    model_config = ConfigDict(populate_by_name=True)


class UpdateResetDateRequest(BaseModel):
    allowance_reset_date: float = Field(..., alias="allowanceResetDate")

    model_config = ConfigDict(populate_by_name=True)


class UpdateSpendRemainingRequest(BaseModel):
    spend_remaining: float = Field(..., alias="spendRemaining")

    model_config = ConfigDict(populate_by_name=True)


class AddUsageRequest(BaseModel):
    response_cost: float = Field(..., alias="responseCost")
    metadata: Optional[Dict[str, Any]] = None

    model_config = ConfigDict(populate_by_name=True)


class AdminUpdateUserRequest(BaseModel):
    monthly_allowance: Optional[float] = Field(default=None, alias="monthlyAllowance")
    allowance_reset_date: Optional[float] = Field(default=None, alias="allowanceResetDate")
    spend_remaining: Optional[float] = Field(default=None, alias="spendRemaining")

    model_config = ConfigDict(populate_by_name=True)


# --- Routes ---
@router.get("/")
def read_root():
    return {"Hello": "World", "Service": "User-Service"}


@router.post("/log/client", status_code=202, dependencies=[per_user_or_ip("client_log")])
def log_client_event(
    payload: ClientLogPayload,
    request: Request,
    logger: ObservabilityService = Depends(get_logger)
):
    """Receives and logs an event from the frontend client."""
    user_id = get_request_user_id(request)

    metadata = payload.metadata or {}
    metadata['client_host'] = request.client.host if request.client else "unknown"
    metadata['user_agent'] = request.headers.get("user-agent")

    logger.log(
        event_type=f"client:{payload.eventType}",
        message=payload.message,
        level=payload.level,
        service="webui",
        user_id=user_id,
        metadata=metadata
    )
    return {"status": "logged"}


@router.get("/providers")
def get_providers(user: dict = Depends(get_current_user)):
    """Get all available providers and their configurations"""
    return get_available_providers(user.get("uid", "anonymous"), user)


@router.get("/providers/{provider}")
def get_provider_config_route(provider: str, user: dict = Depends(get_current_user)):
    """Get configuration for a specific provider"""
    available_providers = get_available_providers(user.get("uid", "anonymous"), user)
    if provider not in available_providers:
        raise HTTPException(status_code=404, detail="Provider not found or not configured")
    return available_providers[provider]


@router.get("/providers/{provider}/models")
def get_provider_models(provider: str, user: dict = Depends(get_current_user)):
    """Get available models for a provider"""
    available_providers = get_available_providers(user.get("uid", "anonymous"), user)
    if provider not in available_providers:
        raise HTTPException(status_code=404, detail="Provider not found or not configured")
    return list(available_providers[provider]["models"].keys())


@router.get("/providers/{provider}/models/{model}")
def get_model_config(provider: str, model: str, user: dict = Depends(get_current_user)):
    """Get configuration for a specific model"""
    available_providers = get_available_providers(user.get("uid", "anonymous"), user)
    if provider not in available_providers:
        raise HTTPException(status_code=404, detail="Provider not found or not configured")
    if model not in available_providers[provider]["models"]:
        raise HTTPException(status_code=404, detail="Model not found")
    return available_providers[provider]["models"][model]


@router.get("/users/me", response_model=PublicUser)
def get_current_user_profile(user: dict = Depends(get_current_user), user_service: UserService = Depends(get_user_service_dep)):
    return user_service.get_user(user.get("uid", "anonymous"), user)


@router.get("/admin/users", response_model=List[PublicUser])
def list_all_users(
    user_service: UserService = Depends(get_user_service_dep),
    _limit: None = _admin_panel_limit,
    _: None = Depends(require_admin_panel),
):
    return user_service.list_users()


@router.put("/admin/users/{user_id}", response_model=PublicUser)
def update_user_allowances(
    user_id: str,
    request: AdminUpdateUserRequest,
    user_service: UserService = Depends(get_user_service_dep),
    _limit: None = _admin_panel_limit,
    _: None = Depends(require_admin_panel),
):
    return user_service.update_user_usage_info(
        user_id,
        monthly_allowance=request.monthly_allowance,
        allowance_reset_date=request.allowance_reset_date,
        spend_remaining=request.spend_remaining,
    )


@router.put("/users/me/monthly-allowance", response_model=PublicUser)
def set_monthly_allowance(
    request: UpdateMonthlyAllowanceRequest,
    user: dict = Depends(get_spend_admin_user),
    user_service: UserService = Depends(get_user_service_dep),
):
    return user_service.set_monthly_allowance(user.get("uid", "anonymous"), request.monthly_allowance, user)


@router.put("/users/me/allowance-reset-date", response_model=PublicUser)
def set_allowance_reset_date(
    request: UpdateResetDateRequest,
    user: dict = Depends(get_spend_admin_user),
    user_service: UserService = Depends(get_user_service_dep),
):
    return user_service.set_reset_date(user.get("uid", "anonymous"), request.allowance_reset_date, user)


@router.post("/users/me/reset-allowance", response_model=PublicUser)
def reset_allowance(user: dict = Depends(get_spend_admin_user), user_service: UserService = Depends(get_user_service_dep)):
    return user_service.reset_allowance(user.get("uid", "anonymous"), user)


@router.put("/users/me/spend-remaining", response_model=PublicUser)
def update_spend_remaining(
    request: UpdateSpendRemainingRequest,
    user: dict = Depends(get_spend_admin_user),
    user_service: UserService = Depends(get_user_service_dep),
):
    return user_service.update_spend_remaining(user.get("uid", "anonymous"), request.spend_remaining, user)


@router.post("/users/me/usage", response_model=PublicUser)
def add_usage_entry(
    request: AddUsageRequest,
    user: dict = Depends(get_spend_admin_user),
    user_service: UserService = Depends(get_user_service_dep),
):
    return user_service.add_usage(user.get("uid", "anonymous"), request.response_cost, request.metadata, user)


# --- API Key Management Routes ---

@router.get("/users/me/api-keys", response_model=PublicApiKeys)
def get_user_api_keys(
    user: dict = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service_dep),
):
    """The current user's API keys, masked: each set key shows only its
    last four characters."""
    return user_service.get_api_keys(user.get("uid", "anonymous"), user)


class UpdateApiKeyRequest(BaseModel):
    provider: str
    api_key: str

    model_config = ConfigDict(populate_by_name=True)


@router.put("/users/me/api-keys", response_model=PublicUser)
def update_user_api_key(
    request: UpdateApiKeyRequest,
    user: dict = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service_dep),
):
    """Update an API key for a specific provider"""
    return user_service.update_api_key(
        user.get("uid", "anonymous"), 
        request.provider, 
        request.api_key, 
        user
    )


@router.delete("/users/me/api-keys/{provider}", response_model=PublicUser)
def delete_user_api_key(
    provider: str,
    user: dict = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service_dep),
):
    """Delete (clear) an API key for a specific provider"""
    return user_service.delete_api_key(user.get("uid", "anonymous"), provider, user)


@router.get("/users/me/api-keys/{provider}/effective")
def get_effective_api_key(
    provider: str,
    user: dict = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service_dep),
):
    """
    Check if an effective API key exists for a provider.
    Returns whether a key is available (does not expose the actual key).
    """
    key = user_service.get_effective_api_key(user.get("uid", "anonymous"), provider, user)
    return {
        "provider": provider,
        "has_key": key is not None and len(key) > 0,
        "source": "user" if user_service.get_api_keys(user.get("uid", "anonymous"), user).model_dump().get(f"{provider}_api_key") else ("env" if key else None)
    }


@router.post("/chat")
def chat(request: ChatRequest, req: Request, background_tasks: BackgroundTasks, user: dict = Depends(get_current_user)):
    """Submit a chat request and get a ticket ID. For those who may author
    agents: a call is paid from this server's keys when the user has none,
    and everyone signed in would otherwise have an allowance to spend."""
    if request.provider == "gofannon":
        # provider "gofannon" runs a deployed agent's code (ISSUE-023).
        require_agent_exec(user)
    elif not can_execute_agent_code(user):
        raise HTTPException(status_code=403, detail=CHAT_DENIED_DETAIL)
    ticket_id = str(uuid.uuid4())
    background_tasks.add_task(process_chat, ticket_id, request, user, req)
    return ChatResponse(
        ticket_id=ticket_id,
        status="pending"
    )


def _require_owner(doc: dict, user: dict, what: str) -> None:
    """404 unless the caller owns ``doc``. A record from before owners were
    recorded has none; only site admins see those."""
    owner = doc.get("user_id")
    if owner == user.get("uid") and owner is not None:
        return
    if owner is None and user.get("is_site_admin"):
        return
    raise HTTPException(status_code=404, detail=f"{what} not found")


@router.get("/chat/{ticket_id}")
def get_chat_status(ticket_id: str, db: DatabaseService = Depends(get_db), user: dict = Depends(get_current_user)):
    """Get the status and result of a chat request"""
    try:
        ticket_data = db.get("tickets", ticket_id)
        _require_owner(ticket_data, user, "Ticket")
        return ChatResponse(
            ticket_id=ticket_data.get("_id", ticket_id),
            status=ticket_data["status"],
            result=ticket_data.get("result"),
            error=ticket_data.get("error")
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/sessions/{session_id}/config")
def update_session_config(session_id: str, config: ProviderConfig, db: DatabaseService = Depends(get_db), user: dict = Depends(get_current_user)):
    """Update session configuration"""
    try:
        session_doc = db.get("sessions", session_id)
    except HTTPException as e:
        if e.status_code == 404:
            session_doc = {"created_at": naive_utc_now().isoformat(), "user_id": user.get("uid")}
        else:
            raise
    else:
        _require_owner(session_doc, user, "Session")
        session_doc.setdefault("user_id", user.get("uid"))

    session_doc["provider_config"] = config.model_dump()
    session_doc["updated_at"] = naive_utc_now().isoformat()

    db.save("sessions", session_id, session_doc)
    return {"message": "Configuration updated", "session_id": session_id}


@router.get("/sessions/{session_id}/config")
def get_session_config(session_id: str, db: DatabaseService = Depends(get_db), user: dict = Depends(get_current_user)):
    """Get session configuration"""
    session_doc = db.get("sessions", session_id)
    _require_owner(session_doc, user, "Session")
    return session_doc.get("provider_config")


@router.delete("/sessions/{session_id}")
def delete_session(session_id: str, db: DatabaseService = Depends(get_db), user: dict = Depends(get_current_user)):
    """Delete a session"""
    _require_owner(db.get("sessions", session_id), user, "Session")
    db.delete("sessions", session_id)
    return {"message": "Session deleted"}


@router.get("/health")
def health_check():
    return {"status": "healthy", "service": "user-service"}


@router.post("/agents", response_model=Agent, status_code=201)
def create_agent(
    request: CreateAgentRequest,
    req: Request,
    db: DatabaseService = Depends(get_db),
    user: dict = Depends(get_author_user),
    logger: ObservabilityService = Depends(get_logger)
):
    """Saves a new agent configuration to the database."""
    agent_data_internal_names = request.model_dump(by_alias=True)
    agent = Agent(**agent_data_internal_names)

    saved_doc_data = agent.model_dump(by_alias=True, mode="json")
    saved_doc = db.save("agents", agent.id, saved_doc_data)

    agent.rev = saved_doc.get("rev")

    logger.log(
        "user_action", f"Agent '{agent.name}' created.",
        user_id=user.get("uid"),
        metadata={"agent_id": agent.id, "agent_name": agent.name, "request": get_sanitized_request_data(req)}
    )
    return agent


@router.get("/agents", response_model=Union[List[Agent], List[AgentSummary]])
async def list_agents(
    req: Request,
    db = Depends(get_async_db),  # async shim — don't block event loop
    user: dict = Depends(get_author_user),
    logger: ObservabilityService = Depends(get_logger),
    summary: bool = False,
):
    """Lists all saved agents.

    ``?summary=true`` sends each agent's name and description without its
    code, schemas or env: what the agent lists show. The whole list was
    over 500 KB on production."""
    all_docs = await db.list_all("agents")
    logger.log("user_action", "Listed all agents.", user_id=user.get("uid"), metadata={"request": get_sanitized_request_data(req)})
    if summary:
        return [AgentSummary(**doc) for doc in all_docs]
    return [Agent(**doc) for doc in all_docs]


@router.get("/agents/{agent_id}", response_model=Agent)
def get_agent(agent_id: str, db: DatabaseService = Depends(get_db), user: dict = Depends(get_author_user)):
    """Retrieves a specific agent by its ID."""
    agent_doc = db.get("agents", agent_id)
    return Agent(**agent_doc)


@router.get("/agents/{agent_id}/chain")
def get_agent_chain(
    agent_id: str,
    db: DatabaseService = Depends(get_db),
    user: dict = Depends(get_author_user),
):
    """Return the transitive call graph for an agent.

    Walks gofannon_agents dependencies recursively (bounded depth, cycle-safe)
    and emits an MCP-server leaf node per distinct tool URL. Used by the
    Chain View UI to show what other agents and tools this agent reaches.
    """
    return build_agent_chain(agent_id, db)


@router.delete("/agents/{agent_id}", status_code=204)
def delete_agent(
    agent_id: str,
    req: Request,
    db: DatabaseService = Depends(get_db),
    user: dict = Depends(get_author_user),
    logger: ObservabilityService = Depends(get_logger)
):
    """Deletes an agent by its ID.

    Always runs undeploy_agent first, which scans the deployments collection
    by the `agentId` field and removes every matching deployment doc. That
    covers friendly_name renames and pre-existing orphans.

    Refused (409) while another saved agent calls it (its gofannonAgents
    lists it): that agent would fail at run time and its pipeline could no
    longer be exported.
    """
    agents = db.list_all("agents")
    callers = sorted(
        f"{a.get('name') or a.get('_id')} ({a.get('_id')})" for a in agents
        if a.get("_id") != agent_id and agent_id in (a.get("gofannonAgents") or [])
    )
    if callers:
        raise HTTPException(
            status_code=409,
            detail=f"This agent is called by {', '.join(callers)}. "
                   "Remove it from those agents before deleting it.",
        )
    try:
        # undeploy_agent is now idempotent and self-healing: safe to call
        # unconditionally, including when there are no deployments or when
        # the agent's friendly_name no longer matches any deployment.
        undeploy_agent(agent_id, db)
        db.delete("agents", agent_id)
        logger.log("user_action", f"Agent '{agent_id}' deleted.", user_id=user.get("uid"), metadata={"agent_id": agent_id, "request": get_sanitized_request_data(req)})
        return
    except HTTPException as e:
        raise e


@router.put("/agents/{agent_id}", response_model=Agent)
def update_agent(
    agent_id: str,
    request: UpdateAgentRequest,
    req: Request,
    db: DatabaseService = Depends(get_db),
    user: dict = Depends(get_author_user),
    logger: ObservabilityService = Depends(get_logger)
):
    """Updates an existing agent configuration."""
    existing_doc = db.get("agents", agent_id)

    update_data = request.model_dump(by_alias=True, exclude_unset=True)
    merged_data = {**existing_doc, **update_data}

    merged_data.pop("_rev", None)
    merged_data.pop("_id", None)

    updated_agent = Agent(_id=agent_id, **merged_data)

    if "createdAt" in existing_doc:
        updated_agent.created_at = existing_doc["createdAt"]
    elif "created_at" in existing_doc:
        updated_agent.created_at = existing_doc["created_at"]
    updated_agent.updated_at = naive_utc_now()

    saved_doc_data = updated_agent.model_dump(by_alias=True, mode="json")
    saved_doc_data["_rev"] = existing_doc.get("_rev")

    saved_doc = db.save("agents", agent_id, saved_doc_data)
    updated_agent.rev = saved_doc.get("rev")

    logger.log(
        "user_action", f"Agent '{updated_agent.name}' updated.",
        user_id=user.get("uid"),
        metadata={"agent_id": agent_id, "agent_name": updated_agent.name, "request": get_sanitized_request_data(req)}
    )
    return updated_agent


@router.post("/mcp/tools")
async def list_mcp_tools(
    request: ListMcpToolsRequest,
    mcp_service: McpClientService = Depends(get_mcp_client_service),
    user: dict = Depends(get_author_user)
):
    """Connects to a remote MCP server and lists its available tools."""
    tools = await mcp_service.list_tools_for_server(request.mcp_url, request.auth_token)
    return {"mcp_url": request.mcp_url, "tools": tools}


@router.post("/agents/generate-code", response_model=GenerateCodeResponse)
async def generate_agent_code(request: GenerateCodeRequest, user: dict = Depends(get_author_user)):
    """Generates agent code based on the provided configuration."""
    from agent_factory import generate_agent_code as generate_code_function
    user_basic_info = {
        "email": user.get("email"),
        "name": user.get("name") or user.get("displayName"),
    }
    code = await generate_code_function(request, user_id=user.get("uid"), user_basic_info=user_basic_info)
    return code


@router.post("/specs/fetch")
async def fetch_spec_from_url(request: FetchSpecRequest, user: dict = Depends(get_author_user)):
    """Fetches OpenAPI/Swagger spec content from a public URL."""
    return await fetch_spec_content(request.url)


@router.post("/agents/{agent_id}/deploy", status_code=201)
def deploy_agent_route(agent_id: str, db: DatabaseService = Depends(get_db), user: dict = Depends(get_author_user)):
    """Registers an agent for internal REST deployment."""
    return deploy_agent(agent_id, db)


@router.delete("/agents/{agent_id}/undeploy", status_code=204)
def undeploy_agent_route(agent_id: str, db: DatabaseService = Depends(get_db), user: dict = Depends(get_author_user)):
    """Removes an agent from the internal REST deployment registry."""
    undeploy_agent(agent_id, db)
    return


@router.get("/agents/{agent_id}/deployment")
def get_agent_deployment_route(agent_id: str, db: DatabaseService = Depends(get_db), user: dict = Depends(get_author_user)):
    """Checks if an agent is deployed and returns its public-facing name."""
    return get_agent_deployment(agent_id, db)


@router.get("/deployments", response_model=List[DeployedApi])
def list_deployments_route(db: DatabaseService = Depends(get_db), user: dict = Depends(get_author_user)):
    """Lists all deployed agents/APIs with their relevant details."""
    deployments = list_deployments_logic(db)
    return [DeployedApi(**dep) for dep in deployments]


@router.post("/agents/run-code/stream", dependencies=_run_start_limit)
async def run_agent_code_stream(
    request: RunCodeRequest,
    req: Request,
    user: dict = Depends(get_agent_exec_user),
    db: DatabaseService = Depends(get_db),
    logger: ObservabilityService = Depends(get_logger),
):
    """Stream a sandbox run as Server-Sent Events.

    Emits one SSE 'event' frame per Trace event as the agent runs,
    then a final 'done' frame carrying {outcome, result, error,
    schema_warnings, ops_log}. The non-streaming /agents/run-code
    endpoint remains for callers that want a bulk response.

    Frame format:
        event: trace
        data: {{...event dict...}}

        event: done
        data: {{outcome, result, error, schema_warnings, ops_log}}
    """
    project = check_project(user, request.project)
    logger.log(
        "user_action",
        "Attempting to run agent code in sandbox (streaming).",
        user_id=user.get("uid"),
        metadata={"request": get_sanitized_request_data(req)},
    )

    user_basic_info = {
        "email": user.get("email"),
        "name": user.get("name") or user.get("displayName"),
        "is_site_admin": bool(user.get("is_site_admin")),
        "viewing_as_user": bool(user.get("viewing_as_user")),
    }

    # The queue is unbounded: emitters never block, because the
    # alternative (drop events on slow consumer) is worse than memory
    # pressure. It is attached to the run record's trace below, with the
    # current loop, so the agent\'s side-thread (Path A executor) routes
    # put_nowait through it instead of corrupting the queue\'s waiters.
    queue: asyncio.Queue = asyncio.Queue()

    # Register this run with the registry + cancel registry so the client 
    # can address it for stop. Stream's runId is emitted as the first SSE event 
    # ("run_id") so RunsScreen can capture it and enable the Stop button. The 
    # streaming endpoint still pins its worker (we haven't moved to the 
    # start-then-subscribe model here), but the runId binding makes stop 
    # wiring possible.
    from services.run_registry import get_run_registry
    from services.run_cancel_registry import publish as register_cancel_token
    from services.cancel_token import CancelToken, bind_token, AgentStopped
    from services.agent_executor import execute_in_thread
    from services.log_redaction import redact_inputs
    from services import run_admission

    _registry = get_run_registry()
    _queue = run_admission.applies(_registry)
    _run_record = await asyncio.to_thread(
        _registry.new_record,
        user_id=user.get("uid") or "anonymous",
        agent_name=request.friendly_name or "sandbox_agent",
        agent_id=request.agent_id,
        # Stored and shown to the project's members: tokens redacted, as
        # /rest/{name}/start does. The run itself gets the inputs as sent.
        input_dict=redact_inputs(copy.deepcopy(request.input_dict)),
        project=project,
        queued=_queue,
    )
    if _queue:
        await asyncio.to_thread(run_admission.admit, _registry, _run_record)
    # Emit into the record's own trace, so /runs/{id}/stream can replay it
    # for a page that reattaches mid-run. A separate Trace here left the
    # record empty until the run ended: a refresh showed nothing.
    trace = _run_record.trace
    trace.attach_queue(queue, loop=asyncio.get_running_loop())
    _cancel_token = CancelToken()
    register_cancel_token(_run_record.run_id, _cancel_token)
    bind_token(_cancel_token)

    # Sentinel posted to the queue when the agent finishes (success
    # or error) so the streaming generator knows to stop pulling.
    DONE_SENTINEL = object()

    # Holders for the final result. Set by the agent task; read by
    # the streamer when it sees DONE_SENTINEL.
    final = {"result": None, "error": None, "schema_warnings": None, "ops_log": None}

    async def run_agent_task():
        try:
            if not await run_admission.wait_turn(_registry, _run_record, _cancel_token):
                final["error"] = run_admission.STOPPED_WHILE_QUEUED
                return
            # Path A: run the agent in a separate OS thread with its
            # own event loop. This keeps THIS worker\'s loop free to
            # serve other requests while the agent does sync CouchDB
            # calls. The factory shape (lambda returning a coro) is
            # what executor.execute_in_thread expects -- the coro
            # has to be instantiated inside the target thread to bind
            # to the right loop.
            def _build_agent_coro():
                return _execute_agent_code(
                    code=request.code,
                    input_dict=request.input_dict,
                    tools=request.tools,
                    gofannon_agents=request.gofannon_agents,
                    db=db,
                    llm_settings=request.llm_settings,
                    user_id=user.get("uid"),
                    user_basic_info=user_basic_info,
                    agent_name=request.friendly_name or "sandbox_agent",
                    trace=trace,
                    env_vars=request.env_vars,
                    project=project,
                )
            result, ops_log = await execute_in_thread(
                _build_agent_coro,
                _cancel_token,
                thread_name=f"agent-{_run_record.run_id[:8]}",
            )
            schema_warnings = validate_output_against_schema(result, request.output_schema)
            if schema_warnings:
                logger.log(
                    "output_schema_mismatch", f"Agent output did not match declared schema: {schema_warnings}",
                    level="WARNING",
                    metadata={"warnings": schema_warnings},
                )
            final["result"] = result
            final["schema_warnings"] = schema_warnings or None
            final["ops_log"] = ops_log or None
            # Update the run registry so /runs and /runs/<id> reflect
            # completion. Without this, every streaming run sits as
            # 'running' until eviction at EVICTION_TTL_SECONDS (1 hour).
            try:
                await _registry.mark_complete_async(
                    _run_record,
                    status="success",
                    result=result,
                    schema_warnings=schema_warnings or None,
                    ops_log=ops_log or None,
                )
            except Exception:
                logger.log(
                    "run_registry_update_failed", f"mark_complete failed for run {_run_record.run_id}",
                    level="ERROR",
                    metadata={"traceback": traceback.format_exc()},
                )
            logger.log(
                "sandbox_run", "Agent code executed successfully (streaming).",
                level="INFO",
                metadata={"request": get_sanitized_request_data(req)},
            )
        except asyncio.CancelledError:
            # event_generator's finally cancels agent_task when the
            # SSE stream closes mid-run (client disconnect, or the
            # frontend's handleStop aborting the fetch). Without
            # explicit handling here, CancelledError would skip past
            # mark_complete and leave the registry record stuck at
            # 'running' indefinitely -- this was the 'silent death'
            # case where no traceback was logged and the run never
            # got a final status.
            #
            # Treat the cancel as a stop: flip the token (if not
            # already) so the agent thread terminates at its next
            # structural boundary, then mark the registry stopped.
            # Re-raise so upstream asyncio task accounting still
            # treats this task as cancelled.
            if not _cancel_token.is_stopped():
                _cancel_token.request_stop()
            try:
                await _registry.mark_complete_async(
                    _run_record,
                    status="stopped",
                    error="Run cancelled (SSE stream closed)",
                    ops_log=final.get("ops_log"),
                )
            except Exception:
                logger.log(
                    "run_registry_update_failed", f"mark_complete failed for run {_run_record.run_id}",
                    level="ERROR",
                    metadata={"traceback": traceback.format_exc()},
                )
            logger.log(
                "sandbox_run_cancelled", f"Streaming run cancelled (SSE closed) for run {_run_record.run_id}",
                level="INFO",
                metadata={"request": get_sanitized_request_data(req)},
            )
            raise
        except (Exception, AgentStopped) as e:
            # AgentStopped now inherits from BaseException so user code
            # can't swallow it via except Exception; we have to name it
            # explicitly here to keep our cleanup-and-mark-complete
            # handler covering it. Same handler logic for error and
            # stop cases below.
            final["error"] = f"{type(e).__name__}: {e}"
            # Distinguish a user-initiated stop from a genuine error.
            # AgentStopped is raised by check_should_stop() when the
            # cancel token flips, propagated by the data store / LLM
            # services. Also check the token directly in case the
            # agent did pure-Python work after the stop, didn't hit
            # a structural check, and exited some other way.
            is_stop = isinstance(e, AgentStopped) or _cancel_token.is_stopped()
            # Wrap registry write in its own try -- if mark_complete
            # itself raises (registry race, etc.), we still want the
            # log line and the DONE_SENTINEL to reach the stream so
            # the client doesn't hang. Leaving the record as 'running'
            # is the symptom we're explicitly trying to avoid.
            try:
                await _registry.mark_complete_async(
                    _run_record,
                    status="stopped" if is_stop else "error",
                    error=f"{type(e).__name__}: {e}",
                    ops_log=final.get("ops_log"),
                )
            except Exception:
                logger.log(
                    "run_registry_update_failed", f"mark_complete failed for run {_run_record.run_id}",
                    level="ERROR",
                    metadata={"traceback": traceback.format_exc()},
                )
            logger.log(
                "sandbox_run_failure", f"Error running agent code (streaming, trace events: {len(trace.events)})",
                level="ERROR",
                metadata={
                    "traceback": traceback.format_exc(),
                    "request": get_sanitized_request_data(req),
                },
            )
        finally:
            await queue.put(DONE_SENTINEL)

    async def event_generator():
        # ISSUE-007 follow-up: emit run_id as the first frame so the
        # client can render the Stop button without waiting for the
        # first trace event.
        yield f"event: run_id\ndata: {json.dumps({'runId': _run_record.run_id, 'status': _run_record.status})}\n\n"

        # Kick off the agent. The task runs concurrently with this
        # generator; events flow through the queue.
        agent_task = asyncio.create_task(run_agent_task())
        # Give the registry a STRONG reference to the task. This is required
        # now that the finally block below no longer awaits or cancels it:
        # once this generator's frame is gone, the registry is the only thing
        # keeping the task reachable, and asyncio holds only weak references
        # ("Save a reference to the result of create_task, to avoid a task
        # disappearing mid-execution" -- asyncio docs).
        #
        # The non-streaming /agents/run-code/start handler already does this;
        # the streaming path never did, because it always awaited or cancelled
        # before returning. Detaching without binding would leave an
        # hours-long pipeline eligible for GC.
        _registry.bind_task(_run_record, agent_task)

        try:
            while True:
                # Use a heartbeat-style wait so a hung agent eventually
                # frees the connection if the client disconnected.
                # 10s gives margin against Apache's 60s Timeout even
                # if intermediate proxies buffer small writes.
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=10.0)
                except asyncio.TimeoutError:
                    # Heartbeat comment frame keeps proxies from
                    # idling out the connection.
                    yield ": heartbeat\n\n"
                    continue

                if item is DONE_SENTINEL:
                    # Agent task finished. Send the done frame with
                    # final state and exit.
                    payload = json.dumps({
                        "outcome": "error" if final["error"] else "success",
                        "result": final["result"],
                        "error": final["error"],
                        "schemaWarnings": final["schema_warnings"],
                        "opsLog": final["ops_log"],
                    })
                    yield f"event: done\ndata: {payload}\n\n"
                    break
                else:
                    # Trace event. JSON-encode with default=str so any
                    # stray non-serialisable values become strings
                    # rather than crashing the stream.
                    payload = json.dumps(item, default=str)
                    yield f"event: trace\ndata: {payload}\n\n"
        finally:
            # Client disconnect DETACHES from the run; it does not kill it.
            #
            # The previous behaviour (await up to 5s, then cancel) meant a tab
            # close, a browser crash, a network glitch, or a render error in
            # the SSE reader all killed an in-flight run. For LLM pipelines
            # that run for minutes to hours, the 5s branch was always the kill
            # path -- it cost 61 of 64 batches on one run and a full scan on
            # another.
            #
            # The task continues; the registry holds a strong reference to it
            # (bound above) and tracks completion via mark_complete in
            # run_agent_task's handlers. A new SSE connection to
            # /runs/{run_id}/stream re-attaches with replay-then-live.
            # POST /runs/{run_id}/stop is now the ONLY way to cancel work --
            # implicit cancellation is gone by design.
            if not agent_task.done():
                logger.log(
                    "sse_disconnect_run_continues",
                    f"SSE closed for run {_run_record.run_id}; run continues "
                    f"in background (detached)",
                    level="INFO",
                    metadata={"run_id": _run_record.run_id},
                )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            # Prevent intermediate proxies from buffering the response.
            # Without this, nginx/cloudflare can hold onto chunks until
            # the response closes — defeats the point of streaming.
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


def _publish_stop_token(run_id: str):
    """A cancel token for a detached run, findable by POST /runs/{id}/stop,
    as the streaming endpoint publishes one."""
    from services.cancel_token import CancelToken
    from services.run_cancel_registry import publish
    token = CancelToken()
    publish(run_id, token)
    return token


async def _await_stoppable(coro, token):
    """Await the agent as its own task, so a stop interrupts it at the await
    it is on, as execute_in_thread does for a streamed run. A stop surfaces
    as AgentStopped; the bound token also stops it at structural checks."""
    from services.cancel_token import AgentStopped
    task = asyncio.create_task(coro)
    loop = asyncio.get_running_loop()
    token.set_on_stop(lambda: loop.call_soon_threadsafe(task.cancel))
    if token.is_stopped():
        task.cancel()
    try:
        return await task
    except asyncio.CancelledError:
        if token.is_stopped():
            raise AgentStopped("Run was cancelled by stop request")
        raise
    finally:
        token.set_on_stop(None)


@router.post("/agents/run-code/start", status_code=202, dependencies=_run_start_limit)
async def start_agent_run(
    request: RunCodeRequest,
    req: Request,
    background_tasks: BackgroundTasks,
    user: dict = Depends(get_agent_exec_user),
    db: DatabaseService = Depends(get_db),
    logger: ObservabilityService = Depends(get_logger),
):
    """Fire-and-forget agent run. Returns ``{run_id}`` immediately.

    The agent executes in a background asyncio task registered with
    RunRegistry. Clients subscribe via ``GET /runs/{run_id}/stream``
    to receive trace events with replay-then-live semantics.
    """
    from services.run_registry import get_run_registry
    from services import run_admission

    project = check_project(user, request.project)
    registry = get_run_registry()
    queue = run_admission.applies(registry)
    record = await asyncio.to_thread(
        registry.new_record,
        user_id=user.get("uid") or "anonymous",
        agent_name=request.friendly_name or "sandbox_agent",
        project=project,
        queued=queue,
    )
    if queue:
        await asyncio.to_thread(run_admission.admit, registry, record)
    token = _publish_stop_token(record.run_id)

    user_basic_info = {
        "email": user.get("email"),
        "name": user.get("name") or user.get("displayName"),
        "is_site_admin": bool(user.get("is_site_admin")),
        "viewing_as_user": bool(user.get("viewing_as_user")),
    }

    async def runner():
        from services.cancel_token import AgentStopped, bind_token
        from services.run_cancel_registry import clear as clear_token
        bind_token(token)
        try:
            if not await run_admission.wait_turn(registry, record, token):
                return
            result, ops_log = await _await_stoppable(_execute_agent_code(
                code=request.code,
                input_dict=request.input_dict,
                tools=request.tools,
                gofannon_agents=request.gofannon_agents,
                db=db,
                llm_settings=request.llm_settings,
                user_id=user.get("uid"),
                user_basic_info=user_basic_info,
                agent_name=record.agent_name,
                trace=record.trace,
                project=project,
            ), token)
            warnings = validate_output_against_schema(result, request.output_schema)
            await registry.mark_complete_async(
                record,
                status="success",
                result=result,
                schema_warnings=warnings or None,
                ops_log=ops_log or None,
            )
        except (Exception, AgentStopped) as e:
            is_stop = isinstance(e, AgentStopped) or token.is_stopped()
            if not is_stop:
                logger.log(
                    "run_failure",
                    f"Run {record.run_id} failed: {type(e).__name__}",
                    level="ERROR",
                    metadata={"traceback": traceback.format_exc()},
                )
            await registry.mark_complete_async(
                record,
                status="stopped" if is_stop else "error",
                error=f"{type(e).__name__}: {e}",
            )
        finally:
            clear_token(record.run_id)

    task = asyncio.create_task(runner())
    registry.bind_task(record, task)

    return {"runId": record.run_id, "status": record.status}


# A run that has appended no trace event for this long is treated as
# abandoned by force_complete_run. Long enough that a slow LLM call
# (the ASVS pipeline routinely runs 300-600s per call) is never
# mistaken for a dead worker; short enough to be useful.
STALE_RUN_SECONDS = 900


class ForceCompleteRequest(BaseModel):
    """Body for POST /runs/{run_id}/force-complete."""

    force: bool = False


def _run_idle_seconds(record) -> Optional[float]:
    """Seconds since this run last appended a trace event.

    Falls back to time since start when the run has produced no events
    at all. Returns None if neither timestamp is usable, in which case
    the caller treats staleness as unknown and allows the clear.
    """
    from datetime import datetime, timezone

    def _age(ts):
        if not ts:
            return None
        try:
            if isinstance(ts, str):
                ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - ts).total_seconds()
        except Exception:
            return None

    events = list(getattr(record.trace, "events", []) or [])
    for ev in reversed(events):
        if isinstance(ev, dict):
            age = _age(ev.get("timestamp") or ev.get("ts"))
            if age is not None:
                return age
        break

    return _age(getattr(record, "started_at", None))


@router.get("/runs")
def list_runs(
    user: dict = Depends(get_current_user),
    agent_id: Optional[str] = None,
    project: Optional[str] = None,
    workload_id: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
):
    """List the current user's recent runs and their projects' (up to 100).

    Pass ``?agent_id=<id>`` to restrict to one agent — the per-agent
    runs screen uses this so its past-runs list only shows that
    agent's history rather than everything the user has ever run.

    ``?project=<name>`` lists that project's runs alone, and
    ``?workload_id=`` one workload's (the Workloads page, B11). Every run
    of a project for its PMC and site admins; for its committers, their own
    (can_see_run).
    """
    from services.run_registry import get_run_registry
    registry = get_run_registry()
    uid = user.get("uid") or ""
    if project:
        project = check_project(user, project)
        records = registry.list_for_user(uid, agent_id=agent_id,
                                         projects=[project] if is_admin(user, project) else [],
                                         workload_id=workload_id, limit=limit)
        records = [r for r in records if r.project == project]
    else:
        records = registry.list_for_user(uid, agent_id=agent_id, projects=pmc_projects(user),
                                         workload_id=workload_id, limit=limit)
    _fill_queue_positions(registry, records)
    return {"runs": [r.to_summary() for r in records]}


def _fill_queue_positions(registry, records) -> None:
    """Tell each queued run how many queued runs are ahead of it."""
    queued = [r for r in records if r.status == "queued"]
    if not queued:
        return
    from services import run_admission
    ahead = run_admission.positions(registry, [r.run_id for r in queued])
    for r in queued:
        r.queue_ahead = ahead.get(r.run_id)


@router.get("/runs/{run_id}")
def get_run(run_id: str, user: dict = Depends(get_current_user)):
    """Fetch a run's full state. Returns 404 if not found or not owned."""
    from services.run_registry import get_run_registry
    registry = get_run_registry()
    record = registry.get(run_id)
    if record is None or not can_see_run(user, record.user_id, record.project):
        # 404 not 403 — don't leak existence to non-owners.
        raise HTTPException(status_code=404, detail="Run not found")
    _fill_queue_positions(registry, [record])
    return record.to_full()


class DiscussMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class DiscussRequest(BaseModel):
    provider: str
    model: str
    messages: List[DiscussMessage]


@router.post("/runs/{run_id}/discuss",
             dependencies=[per_user("run_discuss", get_current_user)])
async def discuss_run(run_id: str, body: DiscussRequest, user: dict = Depends(get_current_user)):
    """Ask a model about a finished run's result (services/run_discussion).

    For anyone who can see the run, on their own allowance. The browser
    sends the conversation; the result comes from the run record. Streams
    server-sent events: one ``context`` (how much of the result the model
    reads), ``delta``s of the answer, then ``done`` or ``error``. Nothing is
    stored."""
    from services import run_discussion as rd
    from services.llm_service import stream_llm
    from services.run_registry import get_run_registry, LIVE_STATUSES
    from dependencies import input_budget
    from services.database_service import get_database_service as _get_db_service
    from services.user_service import get_user_service as _get_user_service

    record = await asyncio.to_thread(get_run_registry().get, run_id)
    if record is None or not can_see_run(user, record.user_id, record.project):
        raise HTTPException(status_code=404, detail="Run not found")
    if record.status in LIVE_STATUSES:
        raise HTTPException(status_code=409, detail="The run hasn't finished.")
    conversation = [m.model_dump() for m in body.messages]
    rd.check_conversation(conversation)
    uid = user.get("uid")
    available = await asyncio.to_thread(get_available_providers, uid, user)
    cfg = rd.check_model(body.provider, body.model, available)
    max_tokens = rd.default_max_tokens(cfg)
    from config.provider_config import PROVIDER_CONFIG as _PROVIDERS
    prefix = _PROVIDERS.get(body.provider, {}).get("litellm_provider_prefix", body.provider)
    messages, info = await asyncio.to_thread(
        rd.build_messages, record, conversation, f"{prefix}/{body.model}", input_budget(cfg, max_tokens))
    basic_info = {
        "email": user.get("email"),
        "name": user.get("name") or user.get("displayName"),
        "is_site_admin": bool(user.get("is_site_admin")),
        "viewing_as_user": bool(user.get("viewing_as_user")),
    }
    user_service = _get_user_service(_get_db_service(settings))
    # Before the stream starts, so a spent allowance is a plain 402/403.
    await asyncio.to_thread(user_service.require_allowance, uid, basic_info=basic_info)
    get_observability_service().log(
        "run_discussion", f"Question about run {run_id} to {body.provider}/{body.model}",
        level="INFO", user_id=uid,
        metadata={"run_id": run_id, "project": record.project, "turns": len(conversation), **info})

    def frame(data: Dict[str, Any]) -> str:
        return f"data: {json.dumps(data)}\n\n"

    async def events():
        yield frame({"type": "context", **info})
        try:
            async for chunk in stream_llm(
                body.provider, body.model, messages,
                {"max_tokens": max_tokens} if max_tokens else {},
                user_service=user_service, user_id=uid, user_basic_info=basic_info,
            ):
                try:
                    text = chunk.choices[0].delta.content
                except (AttributeError, IndexError):
                    text = None
                if text:
                    yield frame({"type": "delta", "text": text})
        except Exception as e:  # the answer so far has gone out; say why it stopped
            yield frame({"type": "error", "message": str(e) or type(e).__name__})
            return
        yield frame({"type": "done"})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/runs/{run_id}/stream")
async def stream_run(run_id: str, user: dict = Depends(get_current_user)):
    """Subscribe to a run's trace events via SSE. Replay-then-live.

    Sends every event already in ``record.trace.events`` first, then
    transitions to live events from a per-subscriber queue. Emits a
    final ``done`` frame when the run completes. Disconnecting does
    NOT terminate the underlying run.
    """
    from services.run_registry import get_run_registry, DONE_SENTINEL, LIVE_STATUSES
    registry = get_run_registry()
    record = await asyncio.to_thread(registry.get, run_id)
    if record is None or not can_see_run(user, record.user_id, record.project):
        raise HTTPException(status_code=404, detail="Run not found")

    if not registry.is_live_here(record):
        # The run executes on another worker (or none). This worker's copy
        # is a snapshot and gets no live events, so follow the stored run
        # instead of waiting on a queue nothing will fill (ISSUE-017).
        return StreamingResponse(
            _follow_stored_run(registry, run_id),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    queue: asyncio.Queue = asyncio.Queue()
    record.trace.add_subscriber(queue, loop=asyncio.get_running_loop())

    async def event_generator():
        # 1. Emit the run_id as the first frame so clients can correlate.
        yield f"event: run_id\ndata: {json.dumps({'runId': run_id})}\n\n"

        # 2. Replay phase — snapshot the events list to avoid races with
        #    appends from the running task. Each replayed event is sent
        #    before we begin consuming the queue.
        replay = list(record.trace.events)
        for ev in replay:
            yield f"event: trace\ndata: {json.dumps(ev, default=str)}\n\n"

        # 3. If the run already finished, drain any "missed" tail from
        #    the queue (the fanout might have placed events while we
        #    were replaying), then emit done and exit.
        if record.status not in LIVE_STATUSES:
            # Send any queued items that arrived during replay.
            while not queue.empty():
                item = queue.get_nowait()
                if item is DONE_SENTINEL:
                    break
                yield f"event: trace\ndata: {json.dumps(item, default=str)}\n\n"
            done_payload = json.dumps({
                "outcome": record.status,
                "result": record.result,
                "error": record.error,
                "schemaWarnings": record.schema_warnings,
                "opsLog": record.ops_log,
            })
            yield f"event: done\ndata: {done_payload}\n\n"
            return

        # 4. Live phase — pull from the queue until DONE_SENTINEL.
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=10.0)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                if item is DONE_SENTINEL:
                    done_payload = json.dumps({
                        "outcome": record.status,
                        "result": record.result,
                        "error": record.error,
                        "schemaWarnings": record.schema_warnings,
                        "opsLog": record.ops_log,
                    })
                    yield f"event: done\ndata: {done_payload}\n\n"
                    return
                yield f"event: trace\ndata: {json.dumps(item, default=str)}\n\n"
        finally:
            record.trace.remove_subscriber(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# How often a stream served by a non-owning worker re-reads the stored run.
FOLLOW_POLL_SECONDS = 1.0
# Comment frames keep proxies from closing an idle stream.
FOLLOW_HEARTBEAT_SECONDS = 10.0


def _done_frame(rec) -> str:
    return "event: done\ndata: " + json.dumps({
        "outcome": rec.status,
        "result": rec.result,
        "error": rec.error,
        "schemaWarnings": rec.schema_warnings,
        "opsLog": rec.ops_log,
    }, default=str) + "\n\n"


async def _follow_stored_run(registry, run_id: str):
    """SSE for a run owned by another worker: replay, then poll until it ends.

    The owning worker checkpoints events every couple of seconds and writes
    the final state on completion; the orphan sweep (ISSUE-022) writes an
    error if that worker dies. Either way this loop reaches a done frame.
    """
    yield f"event: run_id\ndata: {json.dumps({'runId': run_id})}\n\n"
    sent = 0
    marker_sent = False
    since_beat = 0.0
    while True:
        try:
            rec = await asyncio.to_thread(registry.fetch_persisted, run_id)
        except Exception:
            # A database blip, not a missing run: wait and read again.
            await asyncio.sleep(FOLLOW_POLL_SECONDS)
            since_beat += FOLLOW_POLL_SECONDS
            if since_beat >= FOLLOW_HEARTBEAT_SECONDS:
                since_beat = 0.0
                yield ": heartbeat\n\n"
            continue
        if rec is None:
            yield "event: done\ndata: " + json.dumps(
                {"outcome": "error", "error": "Run record not found."}
            ) + "\n\n"
            return
        events = list(rec.trace.events)
        if any("seq" in ev for ev in events):
            # Numbered events: send what follows the last one sent. The
            # cap's marker has no number and is sent once.
            for ev in events:
                s = ev.get("seq")
                if s is None:
                    if not marker_sent:
                        marker_sent = True
                        yield f"event: trace\ndata: {json.dumps(ev, default=str)}\n\n"
                elif s > sent:
                    yield f"event: trace\ndata: {json.dumps(ev, default=str)}\n\n"
                    sent = s
        else:
            # Runs stored before events were numbered.
            for ev in events[sent:]:
                yield f"event: trace\ndata: {json.dumps(ev, default=str)}\n\n"
            sent = max(sent, len(events))
        if rec.status not in ("running", "queued"):
            yield _done_frame(rec)
            return
        await asyncio.sleep(FOLLOW_POLL_SECONDS)
        since_beat += FOLLOW_POLL_SECONDS
        if since_beat >= FOLLOW_HEARTBEAT_SECONDS:
            since_beat = 0.0
            yield ": heartbeat\n\n"


@router.post("/runs/{run_id}/stop", status_code=202)
def stop_run(
    run_id: str,
    user: dict = Depends(get_current_user),
):
    """Request cooperative stop of an in-flight run.

    Sets the run's ``CancelToken``. The next structural boundary
    inside the agent (LLM call, data-store op, gofannon-client call,
    tool entry) raises ``AgentStopped`` and the run terminates with
    status ``stopped``. In-flight LLM requests finish naturally;
    cleanup handlers (``finally:`` blocks, ``httpx`` client closes)
    run before exit. See ISSUE-007 for the cancellation model.

    Authorization: only the run's owner may stop it. After ISSUE-002
    lands, widen to workspace membership.
    """
    # ISSUE-007 cross-worker stop: the registry's request_stop
    # method handles both the local-token-flip fast path (when this
    # worker happens to own the run) and the CouchDB stop_requested
    # write that the owning worker's polling task picks up.
    from services.run_registry import get_run_registry
    outcome = get_run_registry().request_stop(run_id, user.get("uid") or "", user=user)
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="Run not found or already complete")
    if outcome == "forbidden":
        # Whoever started it and the PMC and site admins stop it (B11).
        # Anyone who can't see the run gets 404, so its existence isn't
        # leaked; everyone who can see one may stop it, so 403 is a backstop.
        rec = get_run_registry().get(run_id)
        if rec is not None and can_see_run(user, rec.user_id, rec.project):
            raise HTTPException(status_code=403,
                                detail="Only whoever started this run, or the project's PMC, can stop it")
        raise HTTPException(status_code=404, detail="Run not found")
    if outcome == "persist_failed":
        raise HTTPException(status_code=503, detail="The stop couldn't be recorded; try again")
    # outcome is one of 'flipped_local' or 'persisted_remote'. Both
    # are success cases. The status text gives clients a hint about
    # whether the stop will be immediate (local) or has a small
    # polling-window latency (remote).
    return {"runId": run_id, "status": "stopping", "via": outcome}


@router.post("/runs/{run_id}/force-complete", status_code=200)
async def force_complete_run(
    run_id: str,
    request: ForceCompleteRequest = None,
    user: dict = Depends(get_current_user),
    logger: ObservabilityService = Depends(get_logger),
):
    """Manually clear a run that is stuck in 'running'.

    This is the escape hatch for orphaned records: a run whose owning
    worker died (api container restart, OOM kill) leaves a row that says
    'running' forever, because the task that would have called
    mark_complete no longer exists. POST /stop cannot help -- it flips a
    cancel token that nothing is left to observe.

    SAFETY: refuses by default unless the run has been silent for at
    least STALE_RUN_SECONDS. A healthy run appends trace events
    continuously, so a recent event is strong evidence the pipeline is
    alive and this is a misclick. Pass {"force": true} to override --
    the UI does that only behind a second confirmation.

    Marks the run 'error' rather than 'success': we do not know what the
    pipeline produced, and recording an unverified success would poison
    any downstream consumer that trusts the status field.
    """
    from services.run_registry import get_run_registry

    registry = get_run_registry()
    record = await asyncio.to_thread(registry.get, run_id)
    if record is None or not can_see_run(user, record.user_id, record.project):
        # Same 404-for-forbidden policy as stop_run: don't leak the
        # existence of other users' runs.
        raise HTTPException(status_code=404, detail="Run not found")
    # Clearing a run ends it: the stop rule (B11).
    if not (record.user_id == user.get("uid") or user.get("is_site_admin")
            or is_admin(user, record.project)):
        raise HTTPException(status_code=403,
                            detail="Only whoever started this run, or the project's PMC, can end it")

    if record.status != "running":
        # Already terminal. Idempotent success so a double-click from the
        # UI doesn't surface an error.
        return {
            "runId": run_id,
            "status": record.status,
            "changed": False,
            "detail": "Run was already complete.",
        }

    force = bool(request.force) if request is not None else False
    idle_seconds = _run_idle_seconds(record)

    if not force and idle_seconds is not None and idle_seconds < STALE_RUN_SECONDS:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Run produced an event {int(idle_seconds)}s ago and looks "
                f"alive. Use /runs/{run_id}/stop to cancel it, or retry with "
                f'{{"force": true}} to clear it anyway.'
            ),
        )

    # A live local task means this worker still owns a running pipeline.
    # Clearing the record without cancelling would orphan real work that
    # keeps consuming tokens, so cancel it too.
    if record.task is not None and not record.task.done():
        record.task.cancel()
        logger.log(
            "force_complete_cancelled_live_task",
            f"force-complete cancelled a still-live task for run {run_id}",
            level="WARNING",
            metadata={"run_id": run_id, "idle_seconds": idle_seconds},
        )

    await registry.mark_complete_async(
        record,
        status="error",
        error=(
            "Manually cleared by user. The run was stuck in 'running' with "
            f"no activity for {int(idle_seconds) if idle_seconds is not None else 'an unknown number of'} seconds; "
            "its owning worker had most likely exited. Any work it completed "
            "before being cleared is not reflected here."
        ),
    )
    logger.log(
        "user_action",
        "run_force_completed",
        f"Run {run_id} force-completed by user",
        user_id=user.get("uid"),
        metadata={"run_id": run_id, "idle_seconds": idle_seconds, "forced": force},
    )
    return {"runId": run_id, "status": "error", "changed": True}


@router.post("/agents/run-code", response_model=RunCodeResponse, dependencies=_run_start_limit)
async def run_agent_code(
    request: RunCodeRequest,
    req: Request,
    user: dict = Depends(get_agent_exec_user),
    db: DatabaseService = Depends(get_db),
    logger: ObservabilityService = Depends(get_logger)
):
    """Executes agent code in a sandboxed environment."""
    logger.log("user_action", "Attempting to run agent code in sandbox.", user_id=user.get("uid"), metadata={"request": get_sanitized_request_data(req)})
    project = check_project(user, request.project)
    try:
        user_basic_info = {
            "email": user.get("email"),
            "name": user.get("name") or user.get("displayName"),
            "is_site_admin": bool(user.get("is_site_admin")),
            "viewing_as_user": bool(user.get("viewing_as_user")),
        }
        # Per-request trace. Lives only for this invocation; events
        # are collected as the agent runs and shipped back in the
        # response. On failure we return a structured response with
        # error+trace so the Progress Log can show the partial trace
        # (rather than raising and losing the events the agent
        # already emitted).
        trace = Trace()

        try:
            result, ops_log = await _execute_agent_code(
                code=request.code,
                input_dict=request.input_dict,
                tools=request.tools,
                gofannon_agents=request.gofannon_agents,
                db=db,
                llm_settings=request.llm_settings,
                user_id=user.get("uid"),
                user_basic_info=user_basic_info,
                agent_name=request.friendly_name or "sandbox_agent",
                trace=trace,
                env_vars=request.env_vars,
                project=project,
            )
        except Exception as _exc:
            logger.log(
                "sandbox_run_failure", f"Error running agent code (trace events: {len(trace.events)})",
                level="ERROR",
                metadata={"traceback": traceback.format_exc(), "request": get_sanitized_request_data(req)}
            )
            return RunCodeResponse(
                result=None,
                error=f"{type(_exc).__name__}: {_exc}",
                trace=trace.events or None,
            )

        # Advisory schema check: surface mismatches as warnings in the response.
        # Never fails the run — LLM compliance is best-effort.
        schema_warnings = validate_output_against_schema(result, request.output_schema)
        if schema_warnings:
            logger.log(
                "output_schema_mismatch", f"Agent output did not match declared schema: {schema_warnings}",
                level="WARNING",
                metadata={"warnings": schema_warnings}
            )

        logger.log("sandbox_run", "Agent code executed successfully.", user_id=user.get("uid"), metadata={"request": get_sanitized_request_data(req)})
        return RunCodeResponse(
            result=result,
            schema_warnings=schema_warnings or None,
            ops_log=ops_log or None,
            trace=trace.events or None,
        )

    except Exception as e:
        error_str = f"{type(e).__name__}: {e}"
        tb_str = traceback.format_exc()

        logger.log(
            "sandbox_run_failure", f"Error running agent code: {error_str}", level="ERROR",
            metadata={"traceback": tb_str, "request": get_sanitized_request_data(req)}
        )

        raise e


@router.post("/rest/{friendly_name}", dependencies=_run_start_limit)
async def run_deployed_agent_route(
    friendly_name: str, 
    request: Request, 
    db: DatabaseService = Depends(get_db),
    user: dict = Depends(get_agent_exec_user),
    project: Optional[str] = None,
):
    """Run a deployed agent by its friendly_name. Requires authentication.

    ``?project=<name>`` runs it for a project the caller belongs to: its
    data-store records and memory are the project's (ISSUE-002)."""
    project = check_project(user, project)
    input_dict = await request.json()
    user_basic_info = {
        "email": user.get("email"),
        "name": user.get("name") or user.get("displayName"),
        "is_site_admin": bool(user.get("is_site_admin")),
        "viewing_as_user": bool(user.get("viewing_as_user")),
    }
    return await run_deployed_agent_logic(
        friendly_name, 
        input_dict, 
        db, 
        user_id=user.get("uid"),
        user_basic_info=user_basic_info,
        project=project,
    )


@router.post("/rest/{friendly_name}/start", status_code=202, dependencies=_run_start_limit)
async def start_deployed_agent_run(
    friendly_name: str,
    request: Request,
    user: dict = Depends(get_agent_exec_user),
    db: DatabaseService = Depends(get_db),
    logger: ObservabilityService = Depends(get_logger),
    project: Optional[str] = None,
):
    """Run a DEPLOYED agent by friendly_name, detached. Returns ``{runId}``.

    ``?project=<name>`` runs it for a project the caller belongs to; the
    project's members can then see and stop the run (ISSUE-002).

    This is the pairing of the two halves that already existed separately:

      * ``POST /rest/{friendly_name}`` has the right STATE model -- it loads
        code, tools, gofannon_agents and env_vars from the stored agent
        record, so the caller sends only inputs. But it awaits the result
        inline, which for a multi-hour pipeline means holding one HTTP
        connection open with no runId, no trace, and no way to stop it.

      * ``POST /agents/run-code/start`` has the right EXECUTION model --
        registry record, background task, replay-then-live streaming,
        stoppable -- but takes code and env_vars as a request payload, so
        every caller re-sends the agent (and its secrets) on every run.

    This endpoint loads from the record AND registers the run, so
    /runs/{runId}/stream and /runs/{runId}/stop work on it for free.

    Body is the agent's input_dict, exactly as for the synchronous route:

        POST /rest/asvs_orchestrate/start
        {"sourceRepo": "apache/apisix", "level": "L3", ...}

    Secrets that are genuinely per-run (source/output tokens) still travel
    in the body. Everything configured on the agent -- API keys, model
    tiers, timeouts -- does not.
    """
    project = check_project(user, project)
    input_dict = await request.json()
    if not isinstance(input_dict, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    return await start_deployment_run(friendly_name, input_dict, user, db, logger, project=project)


async def start_deployment_run(
    friendly_name: str,
    input_dict: dict,
    user: dict,
    db: DatabaseService,
    logger: ObservabilityService,
    project: Optional[str] = None,
    workload_id: Optional[str] = None,
    stored_inputs: Optional[dict] = None,
    secrets: Optional[List[str]] = None,
    schedule_id: Optional[str] = None,
) -> dict:
    """Start a deployed agent as a detached, registered run. Shared by
    /rest/{name}/start and workload launches (B11), which check who may
    run it before calling. ``stored_inputs`` is what the run record keeps
    in place of the inputs, when the caller must not keep them all (a
    workload's admin-set inputs). ``secrets`` are values to scrub from all
    the run shows: its trace, result, error and ops log."""
    from services.agent_trace import scrub, secret_variants
    from services.log_redaction import redact_inputs
    from services.run_registry import get_run_registry
    from services import run_admission

    # Resolve the deployment BEFORE registering a run, so an unknown
    # friendly_name is a clean 404 rather than a run that instantly fails.
    try:
        deployment_doc = await asyncio.to_thread(db.get, "deployments", friendly_name)
        agent_id = deployment_doc["agentId"]
        agent_data = await asyncio.to_thread(db.get, "agents", agent_id)
        agent = Agent(**agent_data)
    except HTTPException as e:
        if e.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail=f"No deployed agent named '{friendly_name}'. "
                       f"Deploy it first via POST /agents/{{agent_id}}/deploy.",
            )
        raise
    except KeyError:
        raise HTTPException(
            status_code=500,
            detail=f"Deployment '{friendly_name}' has no agentId; record is malformed.",
        )

    registry = get_run_registry()
    queue = run_admission.applies(registry)
    record = await asyncio.to_thread(
        registry.new_record,
        user_id=user.get("uid") or "anonymous",
        project=project,
        workload_id=workload_id,
        schedule_id=schedule_id,
        queued=queue,
        agent_name=friendly_name,
        agent_id=agent_id,
        # The registry persists input_dict to CouchDB verbatim and returns it
        # from GET /runs/{run_id}, so the raw dict would write live tokens to
        # the database. redact_in_place() is the same filter agent_trace and
        # observability_service already use -- it matches on token SHAPE
        # (github_pat_, sk-ant-, AKIA..., JWT triplets, secret-shaped k=v)
        # rather than on key name, so it catches a credential wherever it sits.
        # redact_inputs() adds inputs named for a secret: a password has no
        # shape.
        # copy.deepcopy first: the function mutates dicts in place, and the
        # agent below needs the unredacted inputs.
        input_dict=redact_inputs(copy.deepcopy(
            stored_inputs if stored_inputs is not None else input_dict)),
    )
    if queue:
        await asyncio.to_thread(run_admission.admit, registry, record)
    token = _publish_stop_token(record.run_id)
    hide = secret_variants(secrets)
    record.trace.scrub_variants = hide

    user_basic_info = {
        "email": user.get("email"),
        "name": user.get("name") or user.get("displayName"),
        "is_site_admin": bool(user.get("is_site_admin")),
        "viewing_as_user": bool(user.get("viewing_as_user")),
    }

    async def runner():
        from services.cancel_token import AgentStopped, bind_token
        from services.run_cancel_registry import clear as clear_token
        bind_token(token)
        try:
            if not await run_admission.wait_turn(registry, record, token):
                return
            result, ops_log = await _await_stoppable(_execute_agent_code(
                code=agent.code,
                input_dict=input_dict,
                tools=agent.tools,
                gofannon_agents=agent.gofannon_agents,
                db=db,
                user_id=user.get("uid"),
                user_basic_info=user_basic_info,
                env_vars=getattr(agent, "env_vars", []),
                agent_name=friendly_name,
                trace=record.trace,
                project=project,
            ), token)
            warnings = validate_output_against_schema(
                result, getattr(agent, "output_schema", None)
            )
            await registry.mark_complete_async(
                record,
                status="success",
                result=scrub(result, hide),
                schema_warnings=warnings or None,
                ops_log=scrub(ops_log, hide) or None,
            )
        except (Exception, AgentStopped) as e:
            is_stop = isinstance(e, AgentStopped) or token.is_stopped()
            if not is_stop:
                logger.log(
                    "deployed_run_failure",
                    f"Deployed run {record.run_id} ({friendly_name}) failed: {type(e).__name__}",
                    level="ERROR",
                    metadata={"traceback": traceback.format_exc(),
                              "run_id": record.run_id,
                              "friendly_name": friendly_name},
                )
            await registry.mark_complete_async(
                record,
                status="stopped" if is_stop else "error",
                error=scrub(f"{type(e).__name__}: {e}", hide),
            )
        finally:
            clear_token(record.run_id)

    task = asyncio.create_task(runner())
    # Strong reference; see the note at the streaming endpoint. Without this
    # the task is GC-eligible as soon as this handler returns.
    registry.bind_task(record, task)

    logger.log(
        "user_action",
        "deployed_run_started",
        f"Started deployed agent '{friendly_name}' as run {record.run_id}",
        user_id=user.get("uid"),
        metadata={"run_id": record.run_id, "friendly_name": friendly_name,
                  "agent_id": agent_id},
    )
    return {"runId": record.run_id, "status": record.status,
            "agentId": agent_id, "friendlyName": friendly_name}


@router.post("/demos/generate-code", response_model=GenerateDemoCodeResponse)
async def generate_demo_app_code(request: GenerateDemoCodeRequest, user: dict = Depends(get_author_user)):
    """
    Generates HTML/CSS/JS for a demo app based on a prompt and selected APIs.
    """
    from agent_factory.demo_factory import generate_demo_code
    try:
        user_basic_info = {
            "email": user.get("email"),
            "name": user.get("name") or user.get("displayName"),
            "is_site_admin": bool(user.get("is_site_admin")),
            "viewing_as_user": bool(user.get("viewing_as_user")),
        }
        code_response = await generate_demo_code(
            request,
            user_id=user.get("uid"),
            user_basic_info=user_basic_info,
        )
        return code_response
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating demo code: {e}")


@router.post("/demos", response_model=DemoApp, status_code=201)
def create_demo_app(request: CreateDemoAppRequest, db: DatabaseService = Depends(get_db), user: dict = Depends(get_author_user)):
    """Saves a new demo app configuration."""
    demo_app_data = request.model_dump(by_alias=True)
    demo_app = DemoApp(**demo_app_data)
    saved_doc_data = demo_app.model_dump(by_alias=True, mode="json")
    saved_doc = db.save("demos", demo_app.id, saved_doc_data)
    demo_app.rev = saved_doc.get("rev")
    return demo_app


@router.get("/demos", response_model=List[DemoApp])
async def list_demo_apps(db = Depends(get_async_db), user: dict = Depends(get_author_user)):
    """Lists all saved demo apps."""
    all_docs = await db.list_all("demos")
    return [DemoApp(**doc) for doc in all_docs]


@router.get("/demos/{demo_id}", response_model=DemoApp)
def get_demo_app(demo_id: str, db: DatabaseService = Depends(get_db), user: dict = Depends(get_author_user)):
    """Retrieves a specific demo app."""
    doc = db.get("demos", demo_id)
    return DemoApp(**doc)


@router.put("/demos/{demo_id}", response_model=DemoApp)
def update_demo_app(demo_id: str, request: CreateDemoAppRequest, db: DatabaseService = Depends(get_db), user: dict = Depends(get_author_user)):
    """Updates an existing demo app."""
    demo_app_data = request.model_dump(by_alias=True)
    updated_model = DemoApp(_id=demo_id, **demo_app_data)
    saved_doc_data = updated_model.model_dump(by_alias=True, mode="json")
    saved_doc = db.save("demos", demo_id, saved_doc_data)
    updated_model.rev = saved_doc.get("rev")
    return updated_model


@router.delete("/demos/{demo_id}", status_code=204)
def delete_demo_app(demo_id: str, db: DatabaseService = Depends(get_db), user: dict = Depends(get_author_user)):
    """Deletes a demo app."""
    db.delete("demos", demo_id)
    return


# ---------------------------------------------------------------------------
# Data store routes
#
# The underlying DataStoreService is also used directly by the agent runtime
# (see AgentDataStoreProxy). These HTTP routes expose the same service for
# the Data Store Viewer UI: browsing namespaces, inspecting records, and
# admin edits.
# ---------------------------------------------------------------------------

def _get_data_store_dep(db: DatabaseService = Depends(get_db)) -> DataStoreService:
    return get_data_store_service(db)


def _store_owner(user: dict, project: Optional[str], write: bool) -> str:
    """Whose data-store records a request reads or changes: the caller's own,
    or with ``?project=<name>`` that project's (ISSUE-002). A project's
    records are its runs' results, so reading them, like changing or
    clearing them, is for its PMC and site admins."""
    from auth.project_access import data_owner

    project = check_project(user, project)
    if project and not is_admin(user, project):
        raise HTTPException(status_code=403, detail=f"{project}'s records are for its PMC")
    return data_owner(user, project)


# A record edited by hand through these routes. Everyone signed in has a
# store of their own, so without a bound one person could fill the
# database at 8 MB (CouchDB's document limit) a request. Runs write through
# the agent's own proxy and aren't held to this.
DATA_STORE_MAX_EDIT_BYTES = int(os.getenv("DATA_STORE_MAX_EDIT_BYTES", str(1024 * 1024)))
DATA_STORE_MAX_NAME_CHARS = 512


def _check_edit(namespace: str, key: str, request: "SetRecordRequest") -> None:
    if len(namespace) > DATA_STORE_MAX_NAME_CHARS or len(key) > DATA_STORE_MAX_NAME_CHARS:
        raise HTTPException(status_code=400, detail=(
            f"A namespace or key is at most {DATA_STORE_MAX_NAME_CHARS} characters"))
    size = len(json.dumps([request.value, request.metadata], default=str))
    if size > DATA_STORE_MAX_EDIT_BYTES:
        raise HTTPException(status_code=413, detail=(
            f"A record edited here is at most {DATA_STORE_MAX_EDIT_BYTES:,} bytes; this is {size:,}"))


@router.get("/data-store/namespaces", response_model=NamespaceListResponse)
async def list_data_store_namespaces(
    db = Depends(get_async_db),
    user: dict = Depends(get_current_user),
    project: Optional[str] = None,
):
    """List every namespace with aggregate stats for the current user.
    Totals may trail recent writes by a minute or so (kept_namespace_stats)."""
    user_id = _store_owner(user, project, write=False)
    stats_map = await db.kept_namespace_stats(user_id)
    namespaces = [
        NamespaceStats(namespace=ns, **data)
        for ns, data in sorted(stats_map.items())
    ]
    total_count = sum(ns.record_count for ns in namespaces)
    total_size = sum(ns.size_bytes for ns in namespaces)
    return NamespaceListResponse(
        namespaces=namespaces,
        total_record_count=total_count,
        total_size_bytes=total_size,
    )


@router.get("/data-store/namespaces/{namespace:path}/records", response_model=List[DataStoreRecord])
def list_records(
    namespace: str,
    db: DatabaseService = Depends(get_db),
    user: dict = Depends(get_current_user),
    project: Optional[str] = None,
):
    """List every record in a namespace (full docs, not paginated).

    Returns the raw records including values. For large namespaces a paginated
    endpoint may be needed later; for now the UI handles up-to-several-thousand
    rows without issue.
    """
    user_id = _store_owner(user, project, write=False)
    docs = db.find("agent_data_store", {"userId": user_id, "namespace": namespace})
    return [DataStoreRecord(**doc) for doc in docs]


@router.get("/data-store/namespaces/{namespace:path}/records/{key:path}", response_model=DataStoreRecord)
def get_record(
    namespace: str,
    key: str,
    store: DataStoreService = Depends(_get_data_store_dep),
    user: dict = Depends(get_current_user),
    project: Optional[str] = None,
):
    """Get a single record by key. Uses :path so keys can contain slashes."""
    user_id = _store_owner(user, project, write=False)
    doc = store.get(user_id, namespace, key)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Record '{key}' not found in '{namespace}'")
    return DataStoreRecord(**doc)


# Declared after the /records routes: with {namespace:path} this pattern
# also matches ".../records" and ".../records/<key>", and FastAPI takes the
# first route that matches.
@router.get("/data-store/namespaces/{namespace:path}", response_model=NamespaceStats)
def get_namespace_stats(
    namespace: str,
    db: DatabaseService = Depends(get_db),
    user: dict = Depends(get_current_user),
    project: Optional[str] = None,
):
    """Stats for a single namespace (record count, size, agents, last update)."""
    user_id = _store_owner(user, project, write=False)
    stats = db.namespace_stats(user_id, namespace)
    if namespace not in stats:
        return NamespaceStats(namespace=namespace, recordCount=0, sizeBytes=0, agents=[])
    return NamespaceStats(namespace=namespace, **stats[namespace])


@router.put("/data-store/namespaces/{namespace:path}/records/{key:path}", response_model=DataStoreRecord,
            dependencies=_data_store_write_limit)
def set_record(
    namespace: str,
    key: str,
    request: SetRecordRequest,
    store: DataStoreService = Depends(_get_data_store_dep),
    user: dict = Depends(get_current_user),
    project: Optional[str] = None,
):
    """Admin edit of a record. Not intended for agent writes — those go
    through AgentDataStoreProxy during execution.
    """
    user_id = _store_owner(user, project, write=True)
    _check_edit(namespace, key, request)
    doc = store.set(
        user_id=user_id,
        namespace=namespace,
        key=key,
        value=request.value,
        agent_name=None,  # admin edit, not an agent write
        metadata=request.metadata,
    )
    return DataStoreRecord(**doc)


@router.delete("/data-store/namespaces/{namespace:path}/records/{key:path}", status_code=204,
               dependencies=_data_store_write_limit)
def delete_record(
    namespace: str,
    key: str,
    store: DataStoreService = Depends(_get_data_store_dep),
    user: dict = Depends(get_current_user),
    project: Optional[str] = None,
):
    """Delete a single record."""
    user_id = _store_owner(user, project, write=True)
    deleted = store.delete(user_id, namespace, key)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Record '{key}' not found in '{namespace}'")
    return


@router.delete("/data-store/namespaces/{namespace:path}", response_model=ClearNamespaceResponse,
               dependencies=_data_store_write_limit)
def clear_namespace(
    namespace: str,
    store: DataStoreService = Depends(_get_data_store_dep),
    user: dict = Depends(get_current_user),
    project: Optional[str] = None,
):
    """Delete every record in a namespace."""
    user_id = _store_owner(user, project, write=True)
    count = store.clear_namespace(user_id, namespace)
    store.db.drop_kept_namespace(user_id, namespace)
    return ClearNamespaceResponse(namespace=namespace, deleted_count=count)


# Pipeline import/export (ISSUE-011). Imported last: it uses get_current_user
# from this module.
from routes_pipelines import router as _pipelines_router  # noqa: E402

router.include_router(_pipelines_router)

# Workloads (B11). Imported last for the same reason.
from routes_workloads import router as _workloads_router  # noqa: E402

router.include_router(_workloads_router)

from routes_proposals import router as _proposals_router  # noqa: E402

router.include_router(_proposals_router)

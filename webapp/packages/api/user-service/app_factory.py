import os
from contextlib import asynccontextmanager
from typing import Iterable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config.routes_config import RouterConfig, resolve_router_configs
from services.observability_service import (
    ObservabilityMiddleware,
    get_observability_service,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler.

    ISSUE-007 persistence: starts two background tasks per worker:

    - The stop poller scans CouchDB every few seconds for runs this
      worker owns where stop_requested has been flipped by another
      worker handling the POST /runs/<id>/stop. It flips the local
      cancel token so the agent terminates.

    - The eviction task deletes completed run records older than the
      retention window (7 days by default).

    - The session sweep deletes sessions past their lifetime or idle
      limit, hourly, when sign-in providers are configured.

    Both are best-effort: failures log and the task continues. On
    shutdown they're cancelled cleanly.
    """
    import asyncio
    from services.run_registry import (
        get_run_registry,
        WORKER_ID,
    )

    logger = get_observability_service()
    logger.log(
        level="INFO",
        event_type="lifecycle",
        message=f"Application startup complete (worker_id={WORKER_ID[:8]}).",
    )

    async def _stop_poller():
        # Interval picked for sub-5s perceived stop latency in the UI
        # while keeping load on CouchDB trivial. The query uses the
        # by_worker_status index so each iteration is one quick read.
        interval = 3.0
        while True:
            try:
                await asyncio.sleep(interval)
                flipped = get_run_registry().poll_owned_stops()
                if flipped:
                    logger.log(
                        level="INFO",
                        event_type="cross_worker_stop",
                        message=f"Stop poller flipped {flipped} local tokens for runs owned by this worker.",
                        metadata={"worker_id": WORKER_ID, "count": flipped},
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Don't let a transient CouchDB blip kill the poller.
                logger.log(
                    level="WARNING",
                    event_type="stop_poller_error",
                    message=f"Stop poller iteration failed: {exc}",
                )

    async def _evictor():
        # Run hourly. The eviction query uses the by_status_completed
        # index and is cheap; the bulk of cost is the actual deletes,
        # which happen rarely (only records >7d old).
        interval = 3600.0
        # First sweep after 60s so a freshly-started worker isn't
        # racing CouchDB index creation.
        await asyncio.sleep(60.0)
        while True:
            try:
                deleted = get_run_registry().evict_old_completed()
                if deleted:
                    logger.log(
                        level="INFO",
                        event_type="run_eviction",
                        message=f"Evicted {deleted} run records older than retention window.",
                        metadata={"count": deleted},
                    )
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.log(
                    level="WARNING",
                    event_type="evictor_error",
                    message=f"Eviction iteration failed: {exc}",
                )
                await asyncio.sleep(interval)

    from services.run_registry import (
        WORKER_HEARTBEAT_SECONDS,
        WORKER_DEAD_AFTER_SECONDS,
    )

    async def _heartbeat():
        # ISSUE-022: the first beat is written before this worker serves a
        # request, so its runs are never mistaken for orphans.
        while True:
            try:
                await asyncio.to_thread(get_run_registry().heartbeat)
                await asyncio.sleep(WORKER_HEARTBEAT_SECONDS)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.log(
                    "heartbeat_error",
                    f"Worker heartbeat failed: {exc}",
                    level="WARNING",
                )
                await asyncio.sleep(WORKER_HEARTBEAT_SECONDS)

    async def _orphan_sweeper():
        # ISSUE-022: runs left "running" by a worker that is gone (restart,
        # deploy, crash) are marked error. Sweep soon after startup, which is
        # when a deploy leaves them behind, then every minute.
        await asyncio.sleep(10.0)
        while True:
            try:
                closed = await asyncio.to_thread(get_run_registry().reconcile_orphans)
                if closed:
                    logger.log(
                        "orphaned_runs_closed",
                        f"Marked {closed} runs as error: their worker stopped "
                        f"heartbeating over {WORKER_DEAD_AFTER_SECONDS:.0f}s ago.",
                        level="INFO",
                        metadata={"count": closed, "worker_id": WORKER_ID},
                    )
                await asyncio.sleep(60.0)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.log(
                    "orphan_sweep_error",
                    f"Orphan sweep failed: {exc}",
                    level="WARNING",
                )
                await asyncio.sleep(60.0)

    async def _event_checkpointer():
        # ISSUE-017: save running runs' new events every 2 s so a stream
        # served by another worker can follow them live.
        while True:
            try:
                await asyncio.sleep(2.0)
                await asyncio.to_thread(get_run_registry().checkpoint_events)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.log(
                    "event_checkpoint_error",
                    f"Event checkpoint failed: {exc}",
                    level="WARNING",
                )

    async def _session_sweeper():
        # Every worker sweeps; that is harmless (see SessionService.sweep_sync).
        # The random start and interval keep the workers from sweeping at
        # the same moment after a deploy.
        import random
        from config import settings as app_settings
        from services.database_service import get_database_service
        from services.session_service import get_session_service
        await asyncio.sleep(random.uniform(60.0, 600.0))
        while True:
            try:
                svc = get_session_service(get_database_service(app_settings))
                deleted = await asyncio.to_thread(svc.sweep_sync)
                if deleted:
                    logger.log(
                        "session_sweep",
                        f"Deleted {deleted} sessions past their lifetime or idle limit.",
                        level="INFO",
                        metadata={"count": deleted},
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.log(
                    "session_sweep_error",
                    f"Session sweep failed: {exc}",
                    level="WARNING",
                )
            await asyncio.sleep(3600.0 + random.uniform(-300.0, 300.0))

    async def _llmao_models():
        # llmao's models and what each is (config/llmao): asked at startup,
        # then every LLMAO_MODELS_REFRESH_SECONDS. A failed ask keeps what
        # there is; only a deployment with llmao configured asks at all.
        from config.llmao import refresh, refresh_wait
        from config.provider_config import PROVIDER_CONFIG
        every = float(os.getenv("LLMAO_MODELS_REFRESH_SECONDS", "300"))
        while True:
            try:
                # Longer while llmao doesn't answer (config/llmao refresh_wait).
                await asyncio.sleep(refresh_wait(every, bool(PROVIDER_CONFIG["llmao"].get("models"))))
                await asyncio.to_thread(refresh, PROVIDER_CONFIG["llmao"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.log("llmao_models_error", f"llmao model refresh failed: {exc}", level="WARNING")

    async def _workload_schedules():
        # Scheduled workload runs (services/schedule_service). Every worker
        # ticks; a slot's first claimant alone starts it.
        import random
        from config import settings as app_settings
        from services.database_service import get_database_service
        from routes import start_deployment_run
        from services import schedule_service
        db = get_database_service(app_settings)
        while True:
            try:
                await asyncio.sleep(schedule_service.TICK_SECONDS + random.uniform(0.0, 5.0))
                await schedule_service.tick(db, logger, start_deployment_run)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.log("workload_schedule_error", f"Schedule tick failed: {exc}", level="WARNING")

    await asyncio.to_thread(get_run_registry().heartbeat)
    llmao_on = bool(os.getenv("LLMAO_API_BASE") and os.getenv("LLMAO_API_KEY"))
    if llmao_on:
        from config.llmao import refresh
        from config.provider_config import PROVIDER_CONFIG
        try:
            got = await asyncio.wait_for(asyncio.to_thread(refresh, PROVIDER_CONFIG["llmao"]), 30.0)
        except Exception:
            got = False
        logger.log("llmao_models", (f"llmao models: {', '.join(PROVIDER_CONFIG['llmao']['models'])}" if got
                                    else "llmao models: could not ask llmao at startup; retrying"),
                   level="INFO" if got else "WARNING")
    poller_task = asyncio.create_task(_stop_poller())
    evictor_task = asyncio.create_task(_evictor())
    heartbeat_task = asyncio.create_task(_heartbeat())
    sweeper_task = asyncio.create_task(_orphan_sweeper())
    checkpoint_task = asyncio.create_task(_event_checkpointer())
    background = (poller_task, evictor_task, heartbeat_task, sweeper_task, checkpoint_task)
    if os.getenv("WORKLOAD_SCHEDULES", "true").lower() not in ("0", "false", "no"):
        background += (asyncio.create_task(_workload_schedules()),)
    if llmao_on:
        background += (asyncio.create_task(_llmao_models()),)
    from auth import get_registry
    if get_registry().has_any():
        background += (asyncio.create_task(_session_sweeper()),)

    try:
        yield
    finally:
        for t in background:
            t.cancel()
        for t in background:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass


def _configure_cors(app: FastAPI) -> None:
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000")
    allowed_origins = [frontend_url]
    print(f"Configured allowed CORS origins: {allowed_origins}")

    cors_options = {
        "allow_origins": allowed_origins,
        "allow_credentials": True,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
    }
    app.add_middleware(
        CORSMiddleware,
        **cors_options,
    )
    for middleware in app.user_middleware:
        if middleware.cls is CORSMiddleware and not hasattr(middleware, "options"):
            setattr(middleware, "options", getattr(middleware, "kwargs", cors_options))


def _include_routers(app: FastAPI, router_configs: Iterable[RouterConfig]) -> None:
    for router_config in resolve_router_configs(router_configs):
        app.include_router(
            router_config.router,
            prefix=router_config.prefix,
            tags=router_config.tags or [],
        )


def create_app() -> FastAPI:
    """Create and configure a FastAPI application instance."""
    # ISSUE-008: install per-agent env_var overlay proxy before anything reads
    # os.environ. Idempotent.
    from services.environ_proxy import install_environ_proxy
    install_environ_proxy()

    app = FastAPI(lifespan=lifespan)
    # Innermost, so a refused request is still logged with its user.
    from services.origin_check import OriginCheckMiddleware
    from services.session_service import SessionService
    app.add_middleware(OriginCheckMiddleware, cookie_name=SessionService.cookie_name())
    app.add_middleware(ObservabilityMiddleware)
    _configure_cors(app)

    # Phase B: initialize the auth provider registry from AUTH_CONFIG.
    # When no providers are configured (or Phase B is disabled), this
    # is a no-op — ProviderRegistry with no entries. The auth router
    # is only mounted when at least one provider is enabled.
    try:
        from config import settings as app_settings
        from auth import init_registry
        providers_cfg = (app_settings.AUTH_CONFIG or {}).get("providers") or []
        registry = init_registry(providers_cfg)
    except Exception as e:
        # Don't fail app startup over an auth config error; Phase B
        # just stays disabled and the legacy Firebase path keeps working.
        get_observability_service().log(
            level="WARNING",
            event_type="security_control_failure",
            message=f"Auth registry init failed: {e}",
        )
        registry = None

    from routes import router
    _include_routers(app, [RouterConfig(router=router)])

    if registry is not None and registry.has_any():
        from routes_auth import router as auth_router
        _include_routers(app, [RouterConfig(router=auth_router)])

    if os.getenv("MEMORY_ENABLED", "false").lower() == "true":
        from routes_memory import router as memory_router
        _include_routers(app, [RouterConfig(router=memory_router)])

    return app

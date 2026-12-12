import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from creatoros.api import (
    auth,
    channel,
    claims,
    clip_metadata,
    content,
    files,
    health,
    jobs,
    media,
    media_stats,
    moments,
    packages,
    profiles,
    providers,
    publishing,
    renders,
    sources,
    thumbnails,
    transcripts,
    usage,
    verification,
    workspaces,
    youtube,
)
from creatoros.config import get_settings
from creatoros.logs import hide_oauth_codes, quiet_http_clients

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
quiet_http_clients()
hide_oauth_codes()

log = logging.getLogger("creatoros")

app = FastAPI(title="CreatorOS API", version="0.1.0")


@app.exception_handler(OperationalError)
def database_unavailable(request: Request, exc: OperationalError) -> JSONResponse:
    """Database unreachable: a 503 the browser can read (an unhandled 500 skips CORS headers)."""
    log.error("database unavailable during %s %s: %s", request.method, request.url.path, exc.orig)
    return JSONResponse(
        status_code=503, content={"detail": "Database unavailable. Try again shortly."}
    )


# Only the web app's origin may call the API from a browser, with credentials (the refresh
# cookie). Web and API must share a site (e.g. app.example.com / api.example.com) for the
# SameSite=Strict refresh cookie to be sent.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().web_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Content-Disposition"],  # so downloads keep their file names
    max_age=600,
)
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(auth.me_router)
app.include_router(workspaces.router)
app.include_router(files.router)
app.include_router(jobs.router)
app.include_router(providers.router)
app.include_router(usage.router)
app.include_router(sources.router)
app.include_router(claims.router)
app.include_router(content.router)
app.include_router(verification.router)
app.include_router(media.router)
app.include_router(media_stats.router)
app.include_router(transcripts.router)
app.include_router(moments.router)
app.include_router(renders.router)
app.include_router(clip_metadata.router)
app.include_router(profiles.router)
app.include_router(channel.router)
app.include_router(packages.router)
app.include_router(thumbnails.router)
app.include_router(publishing.router)
app.include_router(youtube.router)

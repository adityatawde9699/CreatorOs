import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from creatoros.api import auth, files, health, jobs, providers, sources, usage, workspaces
from creatoros.config import get_settings
from creatoros.logs import quiet_http_clients

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
quiet_http_clients()

app = FastAPI(title="CreatorOS API", version="0.1.0")
# Only the web app's origin may call the API from a browser, with credentials (the refresh
# cookie). Web and API must share a site (e.g. app.example.com / api.example.com) for the
# SameSite=Strict refresh cookie to be sent.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().web_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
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

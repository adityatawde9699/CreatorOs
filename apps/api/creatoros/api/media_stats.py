import uuid

from fastapi import APIRouter

from creatoros.api.common import get_owned
from creatoros.auth.deps import CurrentPrincipal, TenantDb
from creatoros.media import stats
from creatoros.models import MediaAsset

router = APIRouter(tags=["media"])


@router.get("/media/{media_id}/stats")
def media_stats(media_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> stats.MediaStats:
    """Word error rate against your corrections, clip decisions, render speed, AI cost and
    time to approved clips for one item. Counted in code from stored rows."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    return stats.compute(db, asset)

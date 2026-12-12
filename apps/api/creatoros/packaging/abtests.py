"""Records of YouTube Studio title/thumbnail tests, entered by the user. Validation follows
what Studio allows and reports (see docs/integrations/youtube.md)."""

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.media.service import MediaError
from creatoros.models import AbTest, ContentPackage, MediaAsset

MIN_VARIANTS, MAX_VARIANTS = 2, 3  # Studio tests up to three
MAX_DAYS = 14  # Studio aims to finish within two weeks
SHARE_TOLERANCE = 1.5  # Studio shows rounded percentages


def tests(db: Session, asset_id: uuid.UUID) -> list[AbTest]:
    return list(
        db.scalars(select(AbTest).where(AbTest.asset_id == asset_id).order_by(AbTest.started_on))
    )


def _variants(
    db: Session, asset: MediaAsset, package_ids: Sequence[uuid.UUID]
) -> list[dict[str, object]]:
    if not MIN_VARIANTS <= len(package_ids) <= MAX_VARIANTS:
        raise MediaError(f"A test compares {MIN_VARIANTS} or {MAX_VARIANTS} packages.")
    if len(set(package_ids)) != len(package_ids):
        raise MediaError("Each package can be in a test once.")
    out: list[dict[str, object]] = []
    for pid in package_ids:
        p = db.get(ContentPackage, pid)
        if p is None or p.asset_id != asset.id:
            raise LookupError("Package not found.")
        out.append(
            {
                "package_id": str(p.id),
                "name": p.name,
                "title": p.title,
                "thumbnail_id": str(p.thumbnail_id) if p.thumbnail_id else None,
            }
        )
    return out


def check_result(
    n: int,
    outcome: str | None,
    winner: int | None,
    shares: Sequence[float] | None,
    started: date,
    ended: date | None,
) -> None:
    today = datetime.now(UTC).date()
    if started > today:
        raise MediaError("The start date can't be in the future.")
    if ended is not None and (ended < started or ended > today):
        raise MediaError("The end date must be between the start date and today.")
    if outcome is None:
        if winner is not None or shares:
            raise MediaError("Choose the outcome YouTube showed before entering results.")
        return
    if ended is None:
        raise MediaError("Enter the date the test ended.")
    if outcome == "winner":
        if winner is None or not 0 <= winner < n:
            raise MediaError("Choose which option won.")
    elif winner is not None:
        raise MediaError("Only a test with a winner has one.")
    if shares is not None:
        if len(shares) != n or any(s < 0 or s > 100 for s in shares):
            raise MediaError(
                f"Enter a watch time share from 0 to 100% for each of the {n} options."
            )
        if abs(sum(shares) - 100) > SHARE_TOLERANCE:
            raise MediaError(
                f"Watch time shares add up to {sum(shares):g}%; they should total 100%."
            )
        if outcome == "winner" and winner is not None and shares[winner] < max(shares):
            raise MediaError("The winner should have the largest watch time share.")


def save(
    db: Session,
    asset: MediaAsset,
    user_id: uuid.UUID,
    *,
    test: AbTest | None,
    kind: str,
    package_ids: Sequence[uuid.UUID],
    started_on: date,
    ended_on: date | None,
    outcome: str | None,
    winner: int | None,
    shares: Sequence[float] | None,
    notes: str | None,
) -> AbTest:
    variants = _variants(db, asset, package_ids)
    check_result(len(variants), outcome, winner, shares, started_on, ended_on)
    if test is None:
        test = AbTest(workspace_id=asset.workspace_id, asset_id=asset.id, created_by=user_id)
        db.add(test)
    test.kind, test.variants, test.started_on, test.ended_on = kind, variants, started_on, ended_on
    test.outcome, test.winner = outcome, winner
    test.watch_time_shares = [round(float(s), 1) for s in shares] if shares else None
    test.notes = notes.strip() if notes and notes.strip() else None
    db.flush()
    audit.record(
        db,
        "media.ab_test_saved",
        workspace_id=asset.workspace_id,
        actor_user_id=user_id,
        target_type="ab_test",
        target_id=test.id,
    )
    db.commit()
    return test


def remove(db: Session, test: AbTest, user_id: uuid.UUID) -> None:
    audit.record(
        db,
        "media.ab_test_removed",
        workspace_id=test.workspace_id,
        actor_user_id=user_id,
        target_type="ab_test",
        target_id=test.id,
    )
    db.delete(test)
    db.commit()

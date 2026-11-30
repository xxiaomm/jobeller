from hashlib import sha256
from json import dumps

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.saved_search import SavedSearch
from app.models.user import User
from app.schemas.saved_search import SavedSearchCreate, SavedSearchRead, SavedSearchUpdate

router = APIRouter(prefix="/api/saved-searches", tags=["saved searches"])
DUPLICATE_SEARCH = "You already have a saved search with these filters"
MAX_SAVED_SEARCHES_PER_USER = 20


def filters_key(filters: dict[str, str]) -> str:
    return sha256(dumps(filters, sort_keys=True).encode()).hexdigest()


@router.get("", response_model=list[SavedSearchRead], response_model_exclude_none=True)
async def list_saved_searches(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[SavedSearch]:
    stmt = select(SavedSearch).where(SavedSearch.user_id == user.id).order_by(SavedSearch.id.desc())
    return list((await db.scalars(stmt)).all())


@router.post(
    "", response_model=SavedSearchRead, response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
)
async def create_saved_search(
    payload: SavedSearchCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SavedSearchRead:
    # Serialize creates for this account before counting, so requests cannot
    # claim the same last slot in separate PostgreSQL transactions.
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    count = await db.scalar(
        select(func.count()).select_from(SavedSearch).where(SavedSearch.user_id == user.id)
    )
    if count >= MAX_SAVED_SEARCHES_PER_USER:
        raise HTTPException(
            status_code=409,
            detail=f"You can save up to {MAX_SAVED_SEARCHES_PER_USER} searches. Delete one to add another.",
        )

    filters = payload.filters.model_dump(exclude_none=True)
    insert = postgresql_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    stmt = (
        insert(SavedSearch)
        .values(user_id=user.id, name=payload.name, filters=filters, filters_key=filters_key(filters))
        .on_conflict_do_nothing(index_elements=[SavedSearch.user_id, SavedSearch.filters_key])
        .returning(SavedSearch)
    )
    search = (await db.scalars(stmt)).one_or_none()
    if search is None:
        raise HTTPException(status_code=409, detail=DUPLICATE_SEARCH)
    result = SavedSearchRead.model_validate(search)
    await db.commit()
    return result


@router.patch("/{search_id}", response_model=SavedSearchRead, response_model_exclude_none=True)
async def update_saved_search(
    search_id: int,
    payload: SavedSearchUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SavedSearchRead:
    fields = payload.model_dump(exclude_none=True)
    if payload.filters is not None:
        fields["filters_key"] = filters_key(fields["filters"])
    stmt = (
        update(SavedSearch)
        .where(SavedSearch.id == search_id, SavedSearch.user_id == user.id)
        .values(**fields)
        .returning(SavedSearch)
    )
    try:
        search = (await db.scalars(stmt)).one_or_none()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=DUPLICATE_SEARCH) from exc
    if search is None:
        raise HTTPException(status_code=404, detail="Saved search not found")
    result = SavedSearchRead.model_validate(search)
    await db.commit()
    return result


@router.delete("/{search_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_saved_search(
    search_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    await db.execute(delete(SavedSearch).where(SavedSearch.id == search_id, SavedSearch.user_id == user.id))
    await db.commit()

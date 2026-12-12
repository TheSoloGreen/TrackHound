"""Only server-regenerated, explicitly approved plans can enter the queue."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core import jobs
from app.core.batches import Approval, Selection, digest, plan
from app.models.database import get_db
from app.models.entities import User
from app.models.schemas import JobResponse

router = APIRouter(prefix="/batch")
Account = Annotated[User, Depends(get_current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


@router.post("/plan")
async def preview(selection: Selection, user: Account, db: Database):
    return await plan(db, user.id, selection)


@router.post("/queue", response_model=JobResponse, status_code=202)
async def approve(request: Approval, user: Account, db: Database):
    reviewed = await plan(db, user.id, request.selection)
    if request.key != reviewed["key"] or not reviewed["ready"]:
        raise HTTPException(409, "No current actions match the plan. Preview again.")
    if not reviewed["enough_space"]:
        raise HTTPException(409, "Insufficient free space for this batch and its backups.")
    items = [dict(id=r["id"], path=r["path"], key=digest(r), skip=r.get("skip")) for r in reviewed["items"]]
    return await jobs.job_manager.enqueue(db, user.id, "batch",
                                          dict(selection=request.selection.model_dump(), items=items))

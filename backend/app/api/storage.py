"""Opt-in file reads and read-only storage reporting. No deletion endpoints."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core import jobs
from app.core.storage import report, workload
from app.models.database import get_db
from app.models.entities import User
from app.models.schemas import JobResponse

router = APIRouter(prefix="/storage")
Account = Annotated[User, Depends(get_current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


class HashApproval(BaseModel):
    confirm: Literal[True]
    rate: Literal[16, 64, 128] = 64


@router.get("")
async def storage(user: Account, db: Database, offset: int = Query(0, ge=0)):
    return await report(db, user.id, offset)


@router.post("/hash", response_model=JobResponse, status_code=202)
async def start_hash(approval: HashApproval, user: Account, db: Database):
    if not (await workload(db, user.id))["candidates"]:
        raise HTTPException(409, "No same-size candidates to check.")
    return await jobs.job_manager.enqueue(db, user.id, "hash", {"rate": approval.rate})

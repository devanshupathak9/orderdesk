from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import get_current_user
from database import get_db
from models import RefundRequest, User
from refund_logic import execute_refund_request
from schema import RefundCreate, RefundRead

router = APIRouter(prefix="/refunds", tags=["refunds"])
DBSession = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.get("", response_model=list[RefundRead])
async def list_my_refunds(current_user: CurrentUser, db: DBSession):
    result = await db.execute(
        select(RefundRequest)
        .where(RefundRequest.user_id == current_user.id)
        .order_by(RefundRequest.id.desc())
    )
    return result.scalars().all()


@router.post("", response_model=RefundRead, status_code=status.HTTP_201_CREATED)
async def request_refund(payload: RefundCreate, current_user: CurrentUser, db: DBSession):
    refund, info = await execute_refund_request(
        db=db,
        user_id=current_user.id,
        order_id=payload.order_id,
        reason=payload.reason,
    )
    if refund is None:
        outcome = info.get("outcome")
        if outcome == "already_requested":
            raise HTTPException(status_code=409, detail=info.get("reason", "Refund already exists"))
        if "not found" in str(info.get("reason", "")).lower():
            raise HTTPException(status_code=404, detail=info["reason"])
        raise HTTPException(status_code=400, detail=info.get("reason", "Order not eligible for refund"))
    return refund

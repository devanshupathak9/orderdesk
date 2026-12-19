from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models import Product, ProductReview
from schema import ProductRead, ProductReviewRead

router = APIRouter(prefix="/products", tags=["products"])
DBSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("", response_model=list[ProductRead])
async def list_products(db: DBSession):
    result = await db.execute(select(Product).order_by(Product.id))
    return result.scalars().all()


@router.get("/{product_id}", response_model=ProductRead)
async def get_product(product_id: int, db: DBSession):
    result = await db.execute(select(Product).where(Product.id == product_id))
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


@router.get("/{product_id}/reviews", response_model=list[ProductReviewRead])
async def get_product_reviews(product_id: int, db: DBSession):
    exists = await db.execute(select(Product.id).where(Product.id == product_id))
    if exists.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Product not found")
    result = await db.execute(
        select(ProductReview)
        .where(ProductReview.product_id == product_id)
        .order_by(ProductReview.id.desc())
    )
    return result.scalars().all()

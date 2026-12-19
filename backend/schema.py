from datetime import datetime
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterUser(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    # Letters, spaces and . ' - only: the name is shown in the UI and must not carry instructions.
    full_name: str | None = Field(default=None, max_length=60, pattern=r"^[A-Za-z][A-Za-z .'-]{0,59}$")


class LoginUser(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    full_name: str | None
    is_active: bool
    is_suspicious: bool = False
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class ProductRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    price: int
    quantity: int
    return_window_days: int
    avg_rating: float = 0.0
    review_count: int = 0
    created_at: datetime


class ProductReviewRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    reviewer_name: str
    rating: int
    title: str
    comment: str
    verified_purchase: bool
    created_at: datetime


class OrderCreate(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(default=1, ge=1, le=20)
    payment_method: str = Field(default="upi", pattern="^(upi|card|cod)$")


class OrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    product_id: int
    quantity: int
    total_amount: int
    order_status: str
    delivered_at: datetime | None
    created_at: datetime


class PaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: int
    user_id: int
    amount: int
    payment_method: str
    payment_status: str
    amount_debited: bool = False
    transaction_ref: str | None
    created_at: datetime


class RefundCreate(BaseModel):
    order_id: int = Field(gt=0)
    reason: str = Field(min_length=3, max_length=500)


class RefundRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: int
    user_id: int
    amount: int
    reason: str
    refund_type: str = "return"
    status: str
    created_at: datetime


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1500)
    session_id: str | None = Field(default=None, max_length=64)


class ChatMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    content: str
    created_at: datetime


class ChatResponse(BaseModel):
    reply: str
    session_id: str
    model: str
    route: str | None = None
    tools_used: list[str] = Field(default_factory=list)
    blocked: bool = False
    trace_id: str | None = None


class ChatResetRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)

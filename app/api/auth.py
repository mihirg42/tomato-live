from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import (
    DUMMY_HASH,
    create_access_token,
    get_current_user,
    unauthorized,
    verify_password,
)
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import (
    LoginRequest,
    TokenResponse,
    UserResponse,
)

router = APIRouter(
    prefix="/api/auth",
    tags=["Authentication"],
)


@router.post("/login", response_model=TokenResponse)
def login(
    request: LoginRequest,
    db: Annotated[Session, Depends(get_db)],
):

    user = db.scalar(select(User).where(User.email == request.email.lower()))

    password_hash = user.password_hash if user and user.password_hash else DUMMY_HASH

    password_valid = verify_password(
        request.password,
        password_hash,
    )

    if user is None or user.password_hash is None or not password_valid:
        raise unauthorized()

    return TokenResponse(access_token=create_access_token(user.id))


@router.get("/me", response_model=UserResponse)
def get_me(
    current_user: Annotated[
        User,
        Depends(get_current_user),
    ],
):

    return current_user

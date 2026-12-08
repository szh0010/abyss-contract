"""
鉴权接口：注册、登录、获取当前用户信息。
"""
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.services.auth_service import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.services.wechat_service import login_by_wechat, WechatLoginError


router = APIRouter(prefix="/api/auth", tags=["鉴权"])


# ===== Schemas =====
class RegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=50)
    password: str = Field(min_length=6, max_length=128)


class LoginRequest(BaseModel):
    username: str
    password: str


class WechatLoginRequest(BaseModel):
    """小程序一键登录：wx.login 拿到的 code，可选首登昵称。"""
    code: str = Field(..., min_length=1, max_length=128)
    nick_name: str | None = Field(default=None, max_length=50)


class UserPublic(BaseModel):
    id: str
    username: str
    current_level: int
    total_score: int


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserPublic
    is_new: bool = False


# ===== Routes =====
@router.post("/register", response_model=TokenResponse, status_code=201)
async def register(
    body: RegisterRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    existing = await db.execute(select(User).where(User.username == body.username))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="用户名已被占用")

    user = User(
        username=body.username,
        hashed_password=hash_password(body.password),
    )
    db.add(user)
    await db.flush()
    await db.refresh(user)

    token = create_access_token(subject=user.username)
    return TokenResponse(
        access_token=token,
        user=UserPublic(
            id=user.id,
            username=user.username,
            current_level=user.current_level,
            total_score=user.total_score,
        ),
    )


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    result = await db.execute(select(User).where(User.username == body.username))
    user = result.scalar_one_or_none()
    if not user or not verify_password(body.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    token = create_access_token(subject=user.username)
    return TokenResponse(
        access_token=token,
        user=UserPublic(
            id=user.id,
            username=user.username,
            current_level=user.current_level,
            total_score=user.total_score,
        ),
    )


@router.get("/me", response_model=UserPublic)
async def me(current: Annotated[User, Depends(get_current_user)]):
    return UserPublic(
        id=current.id,
        username=current.username,
        current_level=current.current_level,
        total_score=current.total_score,
    )


@router.post("/wechat", response_model=TokenResponse, summary="小程序微信一键登录")
async def wechat_login(
    body: WechatLoginRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """
    小程序 wx.login 传 code 到后端，后端换 openid 后建号/查号，签发现有 JWT。
    返回结构与 /login 一致，额外带 is_new 标识首登（前端引导补昵称）。
    """
    try:
        user, token, is_new = await login_by_wechat(
            db, code=body.code, nick_name=body.nick_name
        )
    except WechatLoginError as e:
        raise HTTPException(status_code=e.code, detail=e.message)

    return TokenResponse(
        access_token=token,
        is_new=is_new,
        user=UserPublic(
            id=user.id,
            username=user.username,
            current_level=user.current_level,
            total_score=user.total_score,
        ),
    )

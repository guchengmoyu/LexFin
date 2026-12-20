"""认证接口（docs/06 §5.1）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.constants import Role
from app.core.deps import get_current_user, get_db, require_role
from app.core.response import success
from app.models.user import User
from app.schemas.auth import ChangePasswordRequest, LoginRequest, RegisterRequest
from app.services.auth import auth_service
from app.services.editor_invite import editor_invite_service

router = APIRouter(prefix="/auth", tags=["01 Auth"])


@router.post("/register")
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    data = auth_service.register(
        db,
        username=payload.username,
        password=payload.password,
        real_name=payload.real_name,
        email=payload.email,
        invite_code=payload.invite_code,
    )
    return success(data)


@router.post("/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    return success(auth_service.login(db, payload.username, payload.password))


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return success(auth_service.me(user))


@router.post("/password")
def change_password(
    payload: ChangePasswordRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    auth_service.change_password(db, user, payload.old_password, payload.new_password)
    return success(None)


@router.post("/logout")
def logout():
    """无状态实现，前端负责清除本地 token（docs/06 §5.1）。"""
    return success(None)


# ---------------------------------------------------------------- 管理员：编辑邀请码
@router.get("/editor-invite-code")
def get_editor_invite_code(
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.admin)),
):
    """查看当前有效邀请码；过期码只返回状态与过期时间。仅管理员可访问。"""
    return success(editor_invite_service.get_status(db))


@router.post("/editor-invite-code")
def generate_editor_invite_code(
    db: Session = Depends(get_db),
    user: User = Depends(require_role(Role.admin)),
):
    """生成新的编辑邀请码（24 小时有效）；旧码立即作废。仅管理员可访问。"""
    return success(editor_invite_service.generate(db, user.id))

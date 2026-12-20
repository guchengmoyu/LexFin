"""编辑邀请码：由管理员生成、24 小时有效、同一时刻仅保留一个有效码。"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.editor_invite_code import EditorInviteCode
from app.utils.time import now

_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # 去掉 I/L/O/0/1，便于口头或手工输入
_CODE_CHARS = 12


class EditorInviteService:
    @staticmethod
    def _format(value: Optional[datetime]) -> Optional[str]:
        return value.strftime("%Y-%m-%d %H:%M:%S") if value else None

    def _info(self, row: EditorInviteCode, at: datetime) -> dict[str, Any]:
        valid = row.revoked_at is None and row.expires_at > at
        return {
            "valid": valid,
            "status": "active" if valid else "expired",
            "code": row.code,
            "created_at": self._format(row.created_at),
            "expires_at": self._format(row.expires_at),
            "remaining_seconds": max(0, int((row.expires_at - at).total_seconds())) if valid else 0,
        }

    @staticmethod
    def _new_code() -> str:
        raw = "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_CHARS))
        return "LF-" + "-".join(raw[i : i + 4] for i in range(0, _CODE_CHARS, 4))

    def get_status(self, db: Session) -> dict[str, Any]:
        at = now()
        row = db.scalar(
            select(EditorInviteCode)
            .where(EditorInviteCode.revoked_at.is_(None))
            .order_by(EditorInviteCode.created_at.desc(), EditorInviteCode.id.desc())
            .limit(1)
        )
        if row is None:
            return {
                "valid": False,
                "status": "none",
                "code": None,
                "created_at": None,
                "expires_at": None,
                "remaining_seconds": 0,
            }
        return self._info(row, at)

    def generate(self, db: Session, admin_id: Optional[int]) -> dict[str, Any]:
        """生成新码并使旧码立即失效；新码有效期由配置决定，默认 24 小时。"""
        at = now()
        hours = max(1, int(settings.editor_invite_code_ttl_hours))
        expires_at = at + timedelta(hours=hours)
        db.execute(
            update(EditorInviteCode)
            .where(EditorInviteCode.revoked_at.is_(None))
            .values(revoked_at=at)
        )
        for _ in range(8):
            code = self._new_code()
            exists = db.scalar(select(EditorInviteCode.id).where(EditorInviteCode.code == code))
            if exists is None:
                break
        else:  # pragma: no cover - 密钥空间极大，正常不会走到这里
            raise RuntimeError("无法生成唯一编辑邀请码")
        row = EditorInviteCode(
            code=code,
            created_by=admin_id,
            created_at=at,
            expires_at=expires_at,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return self._info(row, at)

    def is_valid(self, db: Session, code: Optional[str]) -> bool:
        normalized = (code or "").strip().replace(" ", "").upper()
        if not normalized:
            return False
        at = now()
        row_id = db.scalar(
            select(EditorInviteCode.id)
            .where(
                EditorInviteCode.code == normalized,
                EditorInviteCode.revoked_at.is_(None),
                EditorInviteCode.expires_at > at,
            )
            .limit(1)
        )
        return row_id is not None


editor_invite_service = EditorInviteService()

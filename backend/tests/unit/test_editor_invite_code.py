"""动态编辑邀请码：24 小时有效期、旧码失效与注册角色判定。"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import Integer, create_engine, select
from sqlalchemy.orm import Session

from app.core.constants import ErrorCode
from app.core.exceptions import BizError
from app.models.editor_invite_code import EditorInviteCode
from app.models.user import User
from app.services import editor_invite as invite_module
from app.services.auth import AuthService
from app.services.editor_invite import editor_invite_service


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    # SQLite 只有 INTEGER PRIMARY KEY 会自动分配主键；MySQL 的 BIGINT UNSIGNED
    # AUTO_INCREMENT 不受影响。这里仅为单测构建自增表。
    User.__table__.c.id.type = Integer()
    User.__table__.create(engine)
    EditorInviteCode.__table__.create(engine)
    with Session(engine) as session:
        yield session


def _freeze(monkeypatch, value: datetime) -> None:
    monkeypatch.setattr(invite_module, "now", lambda: value)


def test_generate_creates_valid_code_for_24_hours(db, monkeypatch):
    t0 = datetime(2026, 12, 21, 10, 0, 0)
    _freeze(monkeypatch, t0)

    info = editor_invite_service.generate(db, admin_id=1)

    assert info["valid"] is True
    assert info["status"] == "active"
    assert info["code"].startswith("LF-")
    assert len(info["code"]) == 17
    assert info["created_at"] == "2026-12-21 10:00:00"
    assert info["expires_at"] == "2026-12-22 10:00:00"
    assert info["remaining_seconds"] == 24 * 3600
    row = db.scalar(select(EditorInviteCode))
    assert row.created_by == 1
    assert row.revoked_at is None


def test_generate_invalidates_the_previous_code(db, monkeypatch):
    t0 = datetime(2026, 12, 21, 10, 0, 0)
    _freeze(monkeypatch, t0)
    first = editor_invite_service.generate(db, admin_id=1)

    t1 = t0 + timedelta(hours=2)
    _freeze(monkeypatch, t1)
    second = editor_invite_service.generate(db, admin_id=1)

    assert second["code"] != first["code"]
    assert editor_invite_service.is_valid(db, first["code"]) is False
    assert editor_invite_service.is_valid(db, second["code"]) is True
    rows = db.scalars(select(EditorInviteCode).order_by(EditorInviteCode.id)).all()
    assert rows[0].revoked_at == t1
    assert rows[1].revoked_at is None
    assert editor_invite_service.get_status(db)["code"] == second["code"]


def test_expiry_boundary_and_status(db, monkeypatch):
    t0 = datetime(2026, 12, 21, 10, 0, 0)
    _freeze(monkeypatch, t0)
    info = editor_invite_service.generate(db, admin_id=1)

    _freeze(monkeypatch, t0 + timedelta(hours=24) - timedelta(seconds=1))
    before = editor_invite_service.get_status(db)
    assert before["valid"] is True
    assert before["remaining_seconds"] == 1
    assert editor_invite_service.is_valid(db, info["code"]) is True

    _freeze(monkeypatch, t0 + timedelta(hours=24))
    at_expiry = editor_invite_service.get_status(db)
    assert at_expiry["valid"] is False
    assert at_expiry["status"] == "expired"
    assert at_expiry["remaining_seconds"] == 0
    assert editor_invite_service.is_valid(db, info["code"]) is False


def test_register_requires_a_current_generated_code(db, monkeypatch):
    monkeypatch.setattr("app.core.config.settings.password_bcrypt_rounds", 4, raising=False)
    t0 = datetime(2026, 12, 21, 10, 0, 0)
    _freeze(monkeypatch, t0)
    info = editor_invite_service.generate(db, admin_id=1)

    # 输入的码允许小写；有效期内同一个码可用于注册多个编辑者。
    first = AuthService().register(
        db, "edit_code_user1", "Passw0rd", invite_code=info["code"].lower()
    )
    second = AuthService().register(
        db, "edit_code_user2", "Passw0rd", invite_code=info["code"]
    )
    viewer = AuthService().register(db, "plain_viewer_1", "Passw0rd")
    assert first["role"] == second["role"] == "editor"
    assert viewer["role"] == "viewer"

    # 过去写死在配置/环境变量中的编辑码不再授予 editor。
    with pytest.raises(BizError) as exc:
        AuthService().register(
            db, "legacy_code_user", "Passw0rd", invite_code="FINRAG2025"
        )
    assert exc.value.code == ErrorCode.PARAM_INVALID

    _freeze(monkeypatch, t0 + timedelta(hours=25))
    with pytest.raises(BizError) as exc:
        AuthService().register(
            db, "expired_code_user", "Passw0rd", invite_code=info["code"]
        )
    assert exc.value.code == ErrorCode.PARAM_INVALID

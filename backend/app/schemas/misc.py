"""收藏 / 反馈 / 人工校验请求模型（docs/06 §5.10/§5.11）。"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field, field_validator


class FavoriteCreate(BaseModel):
    message_id: int
    note: Optional[str] = Field(None, max_length=500)


class FavoriteUpdate(BaseModel):
    note: Optional[str] = Field(None, max_length=500)


class ArticleFavoriteCreate(BaseModel):
    """收藏法规条文（chunk）或知识点（knowledge_point）。"""

    source_type: str = Field(..., max_length=30)
    source_id: int = Field(..., ge=1)
    document_id: Optional[int] = Field(None, ge=1)
    doc_title: str = Field(..., min_length=1, max_length=300)
    doc_no: Optional[str] = Field(None, max_length=120)
    article_no: Optional[str] = Field(None, max_length=80)
    page_no: Optional[int] = Field(None, ge=1)
    category: Optional[str] = Field(None, max_length=50)
    timeliness: Optional[str] = Field(None, max_length=30)
    snippet: str = Field("", max_length=1000)
    note: Optional[str] = Field(None, max_length=500)

    @field_validator("source_type")
    @classmethod
    def _check_source_type(cls, v: str) -> str:
        if v not in {"chunk", "knowledge_point"}:
            raise ValueError("source_type 仅支持 chunk 或 knowledge_point")
        return v

    @field_validator("doc_title", "snippet", mode="before")
    @classmethod
    def _strip_article_text(cls, v):
        return v.strip() if isinstance(v, str) else v


class ArticleFavoriteUpdate(BaseModel):
    note: Optional[str] = Field(None, max_length=500)


class NewsFavoriteCreate(BaseModel):
    """收藏一条金融资讯：保存发布时快照，避免资讯源后续轮换后记录失效。"""

    news_id: str = Field(..., pattern=r"^[0-9a-f]{16}$")
    title: str = Field(..., min_length=1, max_length=300)
    summary: str = Field("", max_length=1000)
    url: str = Field(..., min_length=8, max_length=1000)
    source_key: str = Field("", max_length=50)
    source_name: str = Field("", max_length=100)
    publisher: Optional[str] = Field(None, max_length=200)
    is_official: bool = False
    category: str = Field("market", max_length=20)
    category_label: str = Field("市场资讯", max_length=50)
    region: str = Field("domestic", max_length=20)
    region_label: str = Field("国内", max_length=20)
    published_at: str = Field("", max_length=40)
    published_ts: int = Field(0, ge=0)

    @field_validator("title", "url", "news_id", "summary", mode="before")
    @classmethod
    def _strip_text(cls, v):
        return v.strip() if isinstance(v, str) else v

    @field_validator("url")
    @classmethod
    def _check_url(cls, v: str) -> str:
        if not v.lower().startswith(("http://", "https://")):
            raise ValueError("资讯链接仅支持 http/https")
        return v

    @field_validator("category")
    @classmethod
    def _check_category(cls, v: str) -> str:
        if v not in {"policy", "market"}:
            raise ValueError("资讯分类非法")
        return v

    @field_validator("region")
    @classmethod
    def _check_region(cls, v: str) -> str:
        if v not in {"domestic", "overseas"}:
            raise ValueError("地区分类非法")
        return v


class FeedbackCreate(BaseModel):
    rating: int = Field(..., description="1 点赞 / -1 点踩")
    reason: Optional[str] = Field(None, max_length=50)
    comment: Optional[str] = Field(None, max_length=1000)

    @field_validator("rating")
    @classmethod
    def _check_rating(cls, v: int) -> int:
        if v not in (1, -1):
            raise ValueError("rating 只能是 1 或 -1")
        return v


class FeedbackUpdate(BaseModel):
    """处理反馈：open 可恢复为待处理，handled / ignored 记录处理人与说明。"""

    status: str = Field(..., description="open / handled / ignored")
    handle_note: Optional[str] = Field(None, max_length=500)

    @field_validator("status")
    @classmethod
    def _check_status(cls, v: str) -> str:
        if v not in {"open", "handled", "ignored"}:
            raise ValueError("status 只能是 open、handled 或 ignored")
        return v


SUGGESTION_CATEGORIES = {
    "feature": "功能建议",
    "content": "内容纠错",
    "experience": "使用体验",
    "other": "其他",
}
SUGGESTION_STATUSES = {"open", "handled", "ignored"}


class SuggestionCreate(BaseModel):
    """用户直接提交意见/建议（不依赖具体问答消息）。"""

    category: str = Field("other", max_length=32)
    content: str = Field(..., min_length=2, max_length=1000)

    @field_validator("category")
    @classmethod
    def _check_category(cls, v: str) -> str:
        if v not in SUGGESTION_CATEGORIES:
            raise ValueError("建议分类非法")
        return v

    @field_validator("content")
    @classmethod
    def _check_content(cls, v: str) -> str:
        value = (v or "").strip()
        if len(value) < 2:
            raise ValueError("建议内容至少 2 个字")
        return value


class SuggestionUpdate(BaseModel):
    """编辑者/管理员处理用户建议；可同时给用户一个处理回复。"""

    status: str = Field(..., description="open / handled / ignored")
    reply: Optional[str] = Field(None, max_length=1000)

    @field_validator("status")
    @classmethod
    def _check_status(cls, v: str) -> str:
        if v not in SUGGESTION_STATUSES:
            raise ValueError("status 只能是 open、handled 或 ignored")
        return v

    @field_validator("reply")
    @classmethod
    def _trim_reply(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        value = v.strip()
        return value or None


class ReviewCreate(BaseModel):
    target_type: str = Field(..., description="answer / knowledge_point")
    target_id: int
    is_correct: int = Field(..., ge=0, le=1)
    error_type: Optional[str] = Field(None, max_length=32)
    comment: Optional[str] = Field(None, max_length=1000)
    batch_no: Optional[str] = Field(None, max_length=40)

    @field_validator("target_type")
    @classmethod
    def _check_target(cls, v: str) -> str:
        if v not in {"answer", "knowledge_point"}:
            raise ValueError("target_type 只能是 answer 或 knowledge_point")
        return v

    @field_validator("error_type")
    @classmethod
    def _check_error_type(cls, v: Optional[str]) -> Optional[str]:
        if v and v not in {
            "retrieval_miss", "hallucination", "citation_wrong", "outdated", "incomplete",
        }:
            raise ValueError("error_type 取值非法")
        return v

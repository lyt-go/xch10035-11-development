"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    # 动作上下文允许携带轮次、区段、用药、回执等业务参数；未知字段透传给领域服务。
    model_config = ConfigDict(extra="allow")

    action: str
    remark: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)

    def action_context(self) -> dict[str, Any]:
        context = dict(self.context)
        context.update(self.model_extra or {})
        if self.remark is not None:
            context.setdefault("说明", self.remark)
        return context

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Set, Tuple

from .contracts import ParamSpec, ToolSpec


class SchemaValidationError(ValueError):
    """Raised when tool arguments violate the declared ParamSpec contract."""


class ToolPermissionError(PermissionError):
    """Raised when a caller role or owner scope is not authorized to invoke a tool."""


class ToolNotFoundError(KeyError):
    """Raised when a plan references an unregistered or non-allowlisted tool."""


class ToolRegistry:
    """Central tool catalog enforcing schema validation, RBAC allowlist, and owner scope."""

    def __init__(self, allowlist: Optional[Iterable[str]] = None) -> None:
        self._specs: Dict[str, ToolSpec] = {}
        self._allowlist: Optional[Set[str]] = set(allowlist) if allowlist is not None else None

    def register(self, spec: ToolSpec) -> None:
        # TODO(chapter-2): 校验工具名、handler 可调用与 allowed_roles 非空后登记。
        raise NotImplementedError("Implement ToolRegistry.register in Chapter 2")

    def list_tools(self, role: Optional[str] = None) -> Tuple[str, ...]:
        raise NotImplementedError("Implement ToolRegistry.list_tools in Chapter 2")

    def get_authorized_spec(self, tool_name: str, role: str) -> ToolSpec:
        # TODO(chapter-2): 检查 allowlist、已注册状态与 RBAC 角色授权。
        raise NotImplementedError("Implement ToolRegistry.get_authorized_spec in Chapter 2")

    def validate_args(self, spec: ToolSpec, owner: str, args: Dict[str, Any]) -> Dict[str, Any]:
        # TODO(chapter-2): 拒绝未声明字段、缺失必填项、错误类型（注意 bool 不是 int）、
        # 枚举越界、长度/数值越界以及 must_match_owner_prefix 越权访问。
        raise NotImplementedError("Implement ToolRegistry.validate_args in Chapter 2")

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Set, Tuple

from .contracts import ParamSpec, ToolSpec


class SchemaValidationError(ValueError):
    """Raised when tool arguments violate the declared ParamSpec contract."""


class ToolPermissionError(PermissionError):
    """Raised when a caller role or owner scope is not authorized to invoke a tool."""


class ToolNotFoundError(KeyError):
    """Raised when a plan references an unregistered or non-allowlisted tool."""


def _check_type(value: Any, expected: str) -> bool:
    if expected == "str":
        return isinstance(value, str)
    if expected == "bool":
        return type(value) is bool
    if expected == "int":
        return type(value) is int
    if expected == "float":
        return type(value) in (int, float)
    return False


class ToolRegistry:
    """Central tool catalog enforcing schema validation, RBAC allowlist, and owner scope."""

    def __init__(self, allowlist: Optional[Iterable[str]] = None) -> None:
        self._specs: Dict[str, ToolSpec] = {}
        self._allowlist: Optional[Set[str]] = set(allowlist) if allowlist is not None else None

    def register(self, spec: ToolSpec) -> None:
        if not spec.name or not isinstance(spec.name, str):
            raise ValueError("tool name must be a non-empty string")
        if spec.handler is None or not callable(spec.handler):
            raise ValueError(f"tool {spec.name!r} must provide a callable handler")
        if not spec.allowed_roles:
            raise ValueError(f"tool {spec.name!r} must declare at least one allowed role")
        self._specs[spec.name] = spec

    def list_tools(self, role: Optional[str] = None) -> Tuple[str, ...]:
        names = []
        for name, spec in sorted(self._specs.items()):
            if self._allowlist is not None and name not in self._allowlist:
                continue
            if role is None or "*" in spec.allowed_roles or role in spec.allowed_roles:
                names.append(name)
        return tuple(names)

    def get_authorized_spec(self, tool_name: str, role: str) -> ToolSpec:
        if self._allowlist is not None and tool_name not in self._allowlist:
            raise ToolNotFoundError(f"tool {tool_name!r} is not in the active allowlist")
        spec = self._specs.get(tool_name)
        if spec is None:
            raise ToolNotFoundError(f"tool {tool_name!r} is not registered")
        if "*" not in spec.allowed_roles and role not in spec.allowed_roles:
            raise ToolPermissionError(
                f"role {role!r} is not permitted to invoke tool {tool_name!r}"
            )
        return spec

    def validate_args(self, spec: ToolSpec, owner: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(args, dict):
            raise SchemaValidationError("tool args must be a JSON object")

        declared = {p.name: p for p in spec.params}
        unknown_keys = set(args.keys()) - set(declared.keys())
        if unknown_keys:
            raise SchemaValidationError(
                f"tool {spec.name!r} received undeclared arguments: {sorted(unknown_keys)}"
            )

        cleaned: Dict[str, Any] = {}
        for name, param in declared.items():
            if name not in args:
                if param.required:
                    raise SchemaValidationError(
                        f"tool {spec.name!r} missing required argument {name!r}"
                    )
                continue

            val = args[name]
            self._validate_param(spec.name, param, owner, val)
            cleaned[name] = val.strip() if isinstance(val, str) else val
        return cleaned

    @staticmethod
    def _validate_param(tool_name: str, param: ParamSpec, owner: str, val: Any) -> None:
        if not _check_type(val, param.param_type):
            raise SchemaValidationError(
                f"{tool_name}.{param.name} expects type {param.param_type}, got {type(val).__name__}"
            )
        if param.enum and val not in param.enum:
            raise SchemaValidationError(
                f"{tool_name}.{param.name} value {val!r} not in allowed enum {param.enum}"
            )
        if isinstance(val, str):
            stripped = val.strip()
            if param.min_len is not None and len(stripped) < param.min_len:
                raise SchemaValidationError(
                    f"{tool_name}.{param.name} length {len(stripped)} < min_len {param.min_len}"
                )
            if param.max_len is not None and len(stripped) > param.max_len:
                raise SchemaValidationError(
                    f"{tool_name}.{param.name} length {len(stripped)} > max_len {param.max_len}"
                )
            if param.must_match_owner_prefix and not stripped.startswith(f"{owner}-"):
                raise ToolPermissionError(
                    f"{tool_name}.{param.name} ({stripped!r}) outside owner {owner!r} scope"
                )
        if type(val) in (int, float):
            if param.min_value is not None and val < param.min_value:
                raise SchemaValidationError(
                    f"{tool_name}.{param.name} value {val} < min_value {param.min_value}"
                )
            if param.max_value is not None and val > param.max_value:
                raise SchemaValidationError(
                    f"{tool_name}.{param.name} value {val} > max_value {param.max_value}"
                )

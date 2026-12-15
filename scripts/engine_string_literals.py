"""Fold statically known strings in engine source."""

import ast


def constant_string(node: ast.AST) -> str | None:
    match node:
        case ast.Constant(value=str(value)):
            return value
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            prefix, suffix = constant_string(left), constant_string(right)
            if prefix is not None and suffix is not None:
                return prefix + suffix
        case ast.FormattedValue(value=expression, conversion=conversion, format_spec=spec):
            value = expression.value if isinstance(expression, ast.Constant) else constant_string(expression)
            if value is None and not isinstance(expression, ast.Constant):
                return None
            pattern = "" if spec is None else constant_string(spec)
            if pattern is not None:
                convert = {ord("s"): str, ord("r"): repr, ord("a"): ascii}.get(conversion)
                try:
                    return format(convert(value) if convert else value, pattern)
                except (TypeError, ValueError, OverflowError):
                    return None
        case (
            ast.JoinedStr(values=parts)
            | ast.Call(
                func=ast.Attribute(value=ast.Constant(value=""), attr="join"),
                args=[ast.List(elts=parts) | ast.Tuple(elts=parts)],
                keywords=[],
            )
        ):
            fragments = []
            for part in parts:
                fragment = constant_string(part)
                if fragment is None:
                    return None
                fragments.append(fragment)
            return "".join(fragments)
    return None

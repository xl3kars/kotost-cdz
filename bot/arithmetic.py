"""Exact arithmetic for standalone numeric questions."""
import ast
import operator
import re
from fractions import Fraction

OPS = {ast.Add: ("+", operator.add), ast.Sub: ("−", operator.sub),
       ast.Mult: ("×", operator.mul), ast.Div: (":", operator.truediv)}


def calculate(text: str) -> str | None:
    expr = re.sub(r"^(?:реши|вычисли|посчитай|сколько будет)\s*:?\s*", "", text.strip(), flags=re.I)
    expr = expr.rstrip("=? ").replace(":", "/").translate(str.maketrans("−×·÷⁄,", "-**//."))
    if len(expr) > 160 or not re.fullmatch(r"[0-9 .()+*/-]+", expr):
        return None
    expr = re.sub(r"(?<![.\d])(\d+) +(\d+)/(\d+)(?![.\d])", r"(\1+\2/\3)", expr)
    steps = []

    def visit(node):
        if isinstance(node, ast.Constant):
            return Fraction(ast.get_source_segment(expr, node))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = visit(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if not isinstance(node, ast.BinOp) or type(node.op) not in OPS:
            raise ValueError
        symbol, op = OPS[type(node.op)]
        left, right = visit(node.left), visit(node.right)
        result = op(left, right)
        rhs = f"({right})" if right < 0 else str(right)
        steps.append(f"<code>{left} {symbol} {rhs} = {result}</code>")
        return result

    try:
        answer = visit(ast.parse(expr, mode="eval").body)
    except ZeroDivisionError:
        return "Выражение не определено. Делить на ноль нельзя."
    except (SyntaxError, ValueError):
        return None
    if not steps or len(steps) > 25 or sum(map(len, steps)) > 3000:
        return None
    return "\n".join([*steps, f"<b>Ответ:</b> <code>{answer}</code>"])

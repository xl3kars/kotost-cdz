"""Exact arithmetic for standalone numeric questions."""
import ast
import operator
import re
from fractions import Fraction

OPS = {ast.Add: ("+", operator.add), ast.Sub: ("−", operator.sub),
       ast.Mult: ("×", operator.mul), ast.Div: (":", operator.truediv)}


def calculate(text: str) -> str | None:
    expr = re.sub(r"^(?:реши|вычисли|посчитай|сколько будет)\s*:?\s*", "", text.strip(), flags=re.I)
    if "=" in expr:
        solved = linear_equation(expr)
        if solved:
            return solved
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


def linear_equation(text: str) -> str | None:
    """Solve ax+b=c and a(x+b)=c with integer inputs and exact substitution."""
    if len(text) > 160 or re.search(r"\d\s+\d", text):
        return None
    expr = re.sub(r"\s+", "", text.lower().replace("−", "-")).removeprefix("уравнение").rstrip(".?")
    match = re.fullmatch(
        r"([+-]?(?:\d+[×·*]?)?)(\()?([xх])([+-]\d+)?(?(2)\))=([+-]?\d+)", expr)
    if not match:
        return None
    coeff, grouped, var, offset, rhs = match.groups()
    coeff = coeff.rstrip("*·×")
    a = int(coeff + "1" if coeff in ("", "-", "+") else coeff)
    b, c = int(offset or 0), int(rhs)
    if not a:
        return None
    expanded = a*b if grouped else b
    root = Fraction(c - expanded, a)
    check = a*(root+b) if grouped else a*root+b
    if check != c:
        return None
    steps = [expr]
    if grouped:
        steps.append(f"{a}{var}{expanded:+d} = {c}")
    if expanded:
        steps.append(f"{a}{var} = {c-expanded}")
    steps.append(f"{var} = {c-expanded} : ({a}) = {root}")
    substitution = expr.split("=")[0].replace(var, f"({root})")
    steps.append(f"Проверка\n{substitution} = {check} ✓")
    steps.append(f"<b>Ответ:</b> {var} = {root}")
    return "\n".join(steps).replace("/", "⁄")

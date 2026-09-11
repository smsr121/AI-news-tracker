"""제한된 수식 평가기.

설정 파일이 수식을 문자열로 담는다:

    formula: "100 * (0.55*D + 0.20*P + 0.25*V)"
    when:    "P == 1.0 and n_sources_raw >= 3"

이렇게 두는 이유는 가중치나 조건을 고칠 때 파이썬 파일을 열지 않게 하려는 것이다.
대신 `eval()` 을 그대로 쓰면 설정 파일이 임의 코드 실행 경로가 된다.

그래서 AST 를 직접 걸어 **허용한 노드만** 통과시킨다:
  - 숫자 리터럴
  - 알려진 변수 이름
  - 사칙연산, 거듭제곱, 단항 마이너스
  - 비교, and / or / not
  - 화이트리스트 함수 호출

속성 접근(`x.y`), 첨자(`x[y]`), 람다, 대입, 그 외 모든 것은 거부한다.
"""

import ast
import math
import operator

_BIN = {
    ast.Add: operator.add, ast.Sub: operator.sub,
    ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.Pow: operator.pow, ast.Mod: operator.mod,
    ast.FloorDiv: operator.floordiv,
}
_CMP = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne,
    ast.Lt: operator.lt, ast.LtE: operator.le,
    ast.Gt: operator.gt, ast.GtE: operator.ge,
}


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


FUNCTIONS = {
    "log2": math.log2,
    "log": math.log,
    "sqrt": math.sqrt,
    "min": min,
    "max": max,
    "abs": abs,
    "round": round,
    "clamp": _clamp,
}


class ExprError(Exception):
    pass


def _eval(node, names):
    if isinstance(node, ast.Expression):
        return _eval(node.body, names)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float, bool)):
            return node.value
        raise ExprError(f"허용되지 않는 리터럴: {node.value!r}")

    if isinstance(node, ast.Name):
        if node.id in names:
            return names[node.id]
        raise ExprError(f"알 수 없는 변수: {node.id}")

    if isinstance(node, ast.BinOp):
        op = _BIN.get(type(node.op))
        if not op:
            raise ExprError(f"허용되지 않는 연산자: {type(node.op).__name__}")
        return op(_eval(node.left, names), _eval(node.right, names))

    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.USub):
            return -_eval(node.operand, names)
        if isinstance(node.op, ast.UAdd):
            return +_eval(node.operand, names)
        if isinstance(node.op, ast.Not):
            return not _eval(node.operand, names)
        raise ExprError(f"허용되지 않는 단항 연산자: {type(node.op).__name__}")

    if isinstance(node, ast.Compare):
        left = _eval(node.left, names)
        for op_node, right_node in zip(node.ops, node.comparators):
            op = _CMP.get(type(op_node))
            if not op:
                raise ExprError(f"허용되지 않는 비교: {type(op_node).__name__}")
            right = _eval(right_node, names)
            if not op(left, right):
                return False
            left = right
        return True

    if isinstance(node, ast.BoolOp):
        vals = [_eval(v, names) for v in node.values]
        return all(vals) if isinstance(node.op, ast.And) else any(vals)

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ExprError("함수는 이름으로만 호출할 수 있다")
        fn = FUNCTIONS.get(node.func.id)
        if not fn:
            raise ExprError(f"허용되지 않는 함수: {node.func.id}")
        if node.keywords:
            raise ExprError("키워드 인자는 지원하지 않는다")
        return fn(*[_eval(a, names) for a in node.args])

    raise ExprError(f"허용되지 않는 구문: {type(node).__name__}")


def evaluate(expression, names):
    """수식 문자열을 주어진 변수로 평가한다."""
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as e:
        raise ExprError(f"수식 구문 오류: {expression!r} — {e}")
    return _eval(tree, names)

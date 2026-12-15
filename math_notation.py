"""Bidirectional converter between Mathcad MathML and human-readable strings."""

import copy
import re
from dataclasses import dataclass, field
from typing import List, Optional, Union
from lxml import etree

from mcdx_utils import MATH_NS

# ---------------------------------------------------------------------------
# AST nodes
# ---------------------------------------------------------------------------

@dataclass
class Define:
    lhs: "ASTNode"
    rhs: "ASTNode"
    is_global: bool = False  # "x ≡ expr": Prime's global definition

@dataclass
class SymEval:
    expr: "ASTNode"
    commands: Optional[List[List[str]]] = None
    result: Optional["ASTNode"] = None

@dataclass
class Equal:
    lhs: "ASTNode"
    rhs: "ASTNode"

@dataclass
class Apply:
    op: str
    args: List["ASTNode"] = field(default_factory=list)

@dataclass
class Id:
    name: str

@dataclass
class Real:
    value: str

@dataclass
class Integer:
    value: str

@dataclass
class Matrix:
    rows: int
    cols: int
    elements: List["ASTNode"] = field(default_factory=list)

@dataclass
class Lambda:
    vars: List[str]
    body: "ASTNode"

@dataclass
class Function:
    name: str
    vars: List[str]

@dataclass
class Indexer:
    base: "ASTNode"
    indices: List["ASTNode"] = field(default_factory=list)

@dataclass
class Placeholder:
    pass

@dataclass
class Parens:
    expr: "ASTNode"

@dataclass
class Command:
    items: List[ASTNode] = field(default_factory=list)

@dataclass
class Eval:
    expr: "ASTNode"
    unit: Optional["ASTNode"] = None  # "x = _ km/hr": show the value in these units

@dataclass
class Str:
    value: str

@dataclass
class Range:
    start: "ASTNode"
    end: "ASTNode"
    step: Optional["ASTNode"] = None  # second value: "0, 0.5..2"

@dataclass
class Program:
    statements: List["ASTNode"] = field(default_factory=list)

@dataclass
class LocalDefine:
    lhs: "ASTNode"
    rhs: "ASTNode"

@dataclass
class If:
    branches: List[tuple] = field(default_factory=list)  # (test, Program): if, then each elseif
    otherwise: Optional[Program] = None

@dataclass
class For:
    var: "ASTNode"
    range: "ASTNode"
    body: Program

@dataclass
class While:
    cond: "ASTNode"
    body: Program

@dataclass
class Return:
    expr: "ASTNode"

@dataclass
class Break:
    pass

@dataclass
class Continue:
    pass

@dataclass
class TryCatch:
    body: Program
    handler: Program

ASTNode = Union[
    Define, SymEval, Equal, Apply, Id, Real, Integer, Matrix, Lambda,
    Function, Indexer, Placeholder, Parens, Command, Eval, Str, Range,
    Program, LocalDefine, If, For, While, Return, Break, Continue, TryCatch,
]

STATEMENTS = (LocalDefine, If, For, While, Return, Break, Continue, TryCatch)

# ---------------------------------------------------------------------------
# Precedence (higher = tighter binding)
# ---------------------------------------------------------------------------
PREC_ASSIGN = 1
PREC_ARROW = 2
PREC_RANGE = 2
PREC_PIPE = 3
PREC_OR = 3.3
PREC_AND = 3.6
PREC_EQUAL = 4
PREC_ADD = 5
PREC_MUL = 6
PREC_UNARY = 7
PREC_POW = 8
PREC_POSTFIX = 9
PREC_ATOM = 10
PREC_POW_RHS = 11  # higher than postfix to force parens around neg, etc.

PRECEDENCE = {
    "plus": PREC_ADD,
    "minus": PREC_ADD,
    "mult": PREC_MUL,
    "div": PREC_MUL,
    "pow": PREC_POW,
    "neg": PREC_UNARY,
    "scale": PREC_MUL,
    "equal": PREC_EQUAL,
    "greaterThan": PREC_EQUAL,
    "lessThan": PREC_EQUAL,
    "greaterOrEqual": PREC_EQUAL,
    "lessOrEqual": PREC_EQUAL,
    "notEqual": PREC_EQUAL,
    "and": PREC_AND,
    "or": PREC_OR,
    "not": PREC_UNARY,
    "indexer": PREC_POSTFIX,
}

INFIX_OPS = {
    "plus": " + ",
    "minus": " - ",
    "mult": " * ",
    "div": " / ",
    "pow": "^",
    "equal": " = ",
    "greaterThan": " > ",
    "lessThan": " < ",
    "greaterOrEqual": " ≥ ",
    "lessOrEqual": " ≤ ",
    "notEqual": " ≠ ",
    "and": " ∧ ",
    "or": " ∨ ",
}

# Comparison and logic operators: text -> ml: element
COMPARISONS = {"=": "equal", ">": "greaterThan", "<": "lessThan", "≥": "greaterOrEqual", ">=": "greaterOrEqual",
               "≤": "lessOrEqual", "<=": "lessOrEqual", "≠": "notEqual", "!=": "notEqual"}

# ---------------------------------------------------------------------------
# MathML -> AST
# ---------------------------------------------------------------------------

def mathml_to_ast(elem: etree._Element) -> ASTNode:
    """Convert a MathML element to an AST."""
    tag = _local_name(elem)
    ns = elem.tag.split("}")[0][1:] if "}" in elem.tag else ""

    if ns != MATH_NS and tag != "math":
        # If it's not in the math namespace, try to get text content
        text = elem.text.strip() if elem.text else ""
        if text:
            return Id(text)
        # Otherwise parse children recursively (shouldn't happen often)
        if len(elem) == 1:
            return mathml_to_ast(elem[0])
        return Apply(tag, [mathml_to_ast(c) for c in elem])

    if tag == "real":
        return Real(elem.text or "0")
    if tag == "integer":
        return Integer(elem.text or "0")
    if tag == "id":
        return Id(id_name(elem))
    if tag == "placeholder":
        return Placeholder()
    if tag == "parens":
        return Parens(mathml_to_ast(elem[0]))
    if tag == "matrix":
        rows = int(elem.get("rows", "1"))
        cols = int(elem.get("cols", "1"))
        return Matrix(rows, cols, [mathml_to_ast(c) for c in elem])
    if tag == "boundVars":
        # Not a standalone expression; handled by callers
        return Apply("boundVars", [mathml_to_ast(c) for c in elem])
    if tag == "command":
        def _flatten_command(el):
            result = []
            for c in el:
                child_tag = _local_name(c)
                if child_tag == "sequence":
                    result.extend(_flatten_command(c))
                elif child_tag == "placeholder":
                    result.append(Placeholder())
                else:
                    result.append(mathml_to_ast(c))
            return result
        return Command(_flatten_command(elem))
    if tag == "symResult":
        if len(elem) == 1:
            return mathml_to_ast(elem[0])
        return Apply("symResult", [mathml_to_ast(c) for c in elem])
    if tag == "symResult":
        if len(elem) == 1:
            return mathml_to_ast(elem[0])
        return Apply("symResult", [mathml_to_ast(c) for c in elem])
    if tag == "degree":
        if len(elem) == 1 and _local_name(elem[0]) == "placeholder":
            return Placeholder()
        if len(elem) == 1:
            return mathml_to_ast(elem[0])
        return Apply("degree", [mathml_to_ast(c) for c in elem])
    if tag == "unitOverride":
        return Placeholder()
    if tag == "eval":
        # eval contains the expression and optional unitOverride
        exprs = [mathml_to_ast(c) for c in elem if _local_name(c) != "unitOverride"]
        override = elem.find(f"{{{MATH_NS}}}unitOverride")
        unit = None
        if override is not None and len(override) and _local_name(override[0]) != "placeholder":
            unit = mathml_to_ast(override[0])
        if len(exprs) == 1:
            return Eval(exprs[0], unit)
        return Eval(Apply("eval", exprs), unit)
    if tag == "str":
        return Str(elem.text or "")
    if tag == "range":
        first, end = (mathml_to_ast(c) for c in elem[:2])
        if _local_name(elem[0]) == "sequence" and len(elem[0]) == 2:
            return Range(mathml_to_ast(elem[0][0]), end, mathml_to_ast(elem[0][1]))
        return Range(first, end)
    if tag == "program":
        return Program([mathml_to_ast(c) for c in elem])
    if tag == "localDefine":
        return LocalDefine(mathml_to_ast(elem[0]), mathml_to_ast(elem[1]))
    if tag == "if":
        node = If()
        for part in elem:
            part_tag = _local_name(part)
            if part_tag == "test":
                node.branches.append([mathml_to_ast(part[0]), None])
            elif part_tag == "then":
                node.branches[-1][1] = _program(part[0])
            elif part_tag in ("elseif", "alsoif"):
                if part_tag == "alsoif":
                    raise ValueError("'also if' is not supported by the notation")
                node.branches.append((mathml_to_ast(part[0][0]), _program(part[1][0])))
            elif part_tag == "else":
                node.otherwise = _program(part[0])
        node.branches = [tuple(b) for b in node.branches]
        return node
    if tag == "for":
        return For(mathml_to_ast(elem[0]), mathml_to_ast(elem[1]), _program(elem[2]))
    if tag == "while":
        return While(mathml_to_ast(elem[0]), _program(elem[1]))
    if tag == "return":
        return Return(mathml_to_ast(elem[0]))
    if tag == "break":
        return Break()
    if tag == "continue":
        return Continue()
    if tag == "tryCatch":
        return TryCatch(_program(elem[0]), _program(elem[1]))
    if tag == "unitedValue":
        # A calculated value with units (result.xml only): value, then unit monomial
        return Apply("unitedValue", [mathml_to_ast(elem[0]), Id(_unit_monomial(elem[1]))])
    if tag == "function":
        name_el = elem.find(f"{{{MATH_NS}}}id")
        name = name_el.text if name_el is not None else ""
        bv = elem.find(f"{{{MATH_NS}}}boundVars")
        vars = []
        if bv is not None:
            for v in bv:
                if _local_name(v) == "id":
                    vars.append(v.text or "")
        return Function(name, vars)
    if tag == "lambda":
        bv = elem.find(f"{{{MATH_NS}}}boundVars")
        vars = []
        if bv is not None:
            for v in bv:
                if _local_name(v) == "id":
                    vars.append(v.text or "")
        body = None
        for c in elem:
            if _local_name(c) != "boundVars":
                body = mathml_to_ast(c)
                break
        return Lambda(vars, body or Placeholder())
    if tag == "globalDefine" and len(elem) == 2:
        children = [mathml_to_ast(c) for c in elem]
        rhs = children[1]
        if isinstance(rhs, Apply) and rhs.op == "eval":
            rhs = Eval(rhs.args[0]) if rhs.args else Eval(Placeholder())
        return Define(children[0], rhs, True)
    if tag == "define":
        children = [mathml_to_ast(c) for c in elem]
        if len(children) >= 2:
            # Check if rhs is symEval
            rhs = children[1]
            if isinstance(rhs, Apply) and rhs.op == "symEval":
                # Convert Apply("symEval", ...) to SymEval node
                expr = rhs.args[0] if len(rhs.args) > 0 else Placeholder()
                commands = []
                result = None
                for arg in rhs.args[1:]:
                    if isinstance(arg, Command):
                        commands.append(arg.items)
                    elif isinstance(arg, Apply) and arg.op == "symResult":
                        result = arg.args[0] if arg.args else None
                    else:
                        result = arg
                rhs = SymEval(expr, commands if commands else None, result)
            elif isinstance(rhs, Apply) and rhs.op == "eval":
                rhs = Eval(rhs.args[0]) if rhs.args else Eval(Placeholder())
            return Define(children[0], rhs)
        return Apply("define", children)
    if tag == "symEval":
        children = [mathml_to_ast(c) for c in elem]
        expr = children[0] if len(children) > 0 else Placeholder()
        commands = []
        result = None
        for child in children[1:]:
            if isinstance(child, Command):
                commands.append(child.items)
            elif isinstance(child, Apply) and child.op == "symResult":
                result = child.args[0] if child.args else None
            else:
                result = child
        return SymEval(expr, commands if commands else None, result)
    if tag == "apply":
        op_el = elem[0] if len(elem) > 0 else None
        op = _local_name(op_el) if op_el is not None else "unknown"
        arg_els = list(elem[1:])
        if op == "id" and len(arg_els) == 1 and _local_name(arg_els[0]) == "sequence":
            arg_els = list(arg_els[0])  # f(a, b): Prime wraps several arguments in one sequence
        args = [mathml_to_ast(c) for c in arg_els]
        if op == "id" and op_el is not None and id_name(op_el):
            return Apply(id_name(op_el), args)

        # Special forms
        if op == "derivative":
            # derivative(lambda(boundVars(x), expr), degree)
            lam = args[0] if len(args) > 0 else None
            var = None
            body = None
            degree_node = None
            if len(args) > 1:
                deg = args[1]
                if isinstance(deg, Apply) and deg.op == "degree":
                    if deg.args and not isinstance(deg.args[0], Placeholder):
                        degree_node = deg.args[0]
                elif not isinstance(deg, Placeholder):
                    degree_node = deg
            if isinstance(lam, Lambda):
                var = lam.vars[0] if lam.vars else None
                body = lam.body
            if var and body:
                result = [body, Id(var)]
                if degree_node is not None:
                    result.append(degree_node)
                return Apply("derivative", result)
            return Apply("derivative", args)
        if op == "integral":
            lam = args[0] if len(args) > 0 else None
            var = None
            body = None
            lower = Placeholder()
            upper = Placeholder()
            algorithm = None
            for arg in args[1:]:
                if isinstance(arg, Apply):
                    if arg.op == "lowerBound" and arg.args:
                        lower = arg.args[0]
                    elif arg.op == "upperBound" and arg.args:
                        upper = arg.args[0]
                elif isinstance(arg, Id) and arg.name.startswith("autoSelect"):
                    algorithm = arg
            if isinstance(lam, Lambda):
                var = lam.vars[0] if lam.vars else None
                body = lam.body
            if var and body:
                result = [body, Id(var), lower, upper]
                if algorithm:
                    result.append(algorithm)
                return Apply("integral", result)
            return Apply("integral", args)
        if op == "limit":
            lam = args[0] if len(args) > 0 else None
            var = None
            body = None
            if isinstance(lam, Lambda):
                var = lam.vars[0] if lam.vars else None
                body = lam.body
            limit_val = args[1] if len(args) > 1 else Placeholder()
            if var and body:
                return Apply("limit", [body, Id(var), limit_val])
            return Apply("limit", args)
        if op == "indexer":
            base = args[0] if len(args) > 0 else Placeholder()
            return Indexer(base, args[1:])
        if op == "nthRoot":
            degree = args[0] if len(args) > 0 else Placeholder()
            radicand = args[1] if len(args) > 1 else Placeholder()
            if isinstance(degree, Placeholder):
                return Apply("sqrt", [radicand])
            return Apply("nthroot", [degree, radicand])
        if op == "scale":
            return Apply("scale", args)

        return Apply(op, args)

    # Fallback: wrap children in an Apply
    return Apply(tag, [mathml_to_ast(c) for c in elem])


def _local_name(elem: etree._Element) -> str:
    return elem.tag.split("}")[1] if "}" in elem.tag else elem.tag


def _program(elem: etree._Element) -> "Program":
    node = mathml_to_ast(elem)
    if not isinstance(node, Program):
        raise ValueError(f"expected a program block, got {_local_name(elem)}")
    return node


# Unit names in calculated results (result.xml) -> the symbols Prime shows.
UNIT_SYMBOLS = {
    "meter": "m", "second": "s", "kilogram": "kg", "gram": "gm", "ampere": "A", "kelvin": "K",
    "mole": "mol", "candela": "cd", "newton": "N", "joule": "J", "watt": "W", "pascal": "Pa",
    "hertz": "Hz", "coulomb": "C", "volt": "V", "ohm": "Ω", "farad": "F", "henry": "H",
    "siemens": "S", "weber": "Wb", "tesla": "T", "radian": "rad", "steradian": "sr",
    "lumen": "lm", "lux": "lx", "becquerel": "Bq", "gray": "Gy", "sievert": "Sv", "liter": "L",
    "minute": "min", "hour": "hr", "day": "day", "degree": "deg", "degreeCelsius": "°C",
}


def _unit_monomial(elem: etree._Element) -> str:
    """``m/s^2`` for a ``u:unitMonomial`` (meter^1 second^-2)."""
    num, den = [], []
    for ref in elem:
        name = UNIT_SYMBOLS.get(ref.get("unit", ""), ref.get("unit", ""))
        n, d = int(ref.get("power-numerator", "1")), int(ref.get("power-denominator", "1"))
        power = abs(n) if d == 1 else f"{{{abs(n)}/{d}}}"
        part = name if power == 1 else f"{name}^{power}"
        (num if n > 0 else den).append(part)
    text = "*".join(num) or "1"
    if den:
        text += "/" + ("*".join(den) if len(den) == 1 else "{" + "*".join(den) + "}")
    return text


# ---------------------------------------------------------------------------
# AST -> String
# ---------------------------------------------------------------------------

def ast_to_string(node: ASTNode) -> str:
    return _ast_to_string(node)


def _block(node: "Program", required: bool) -> str:
    """``{a; b}``. Where braces could also be grouping (not after if/for/...),
    a block of one plain expression is written ``{x;}``."""
    parts = [_statement_to_string(s) for s in node.statements]
    plain_single = len(node.statements) == 1 and not isinstance(node.statements[0], STATEMENTS)
    return "{" + "; ".join(parts) + (";" if plain_single and not required else "") + "}"


def _statement_to_string(node: ASTNode) -> str:
    if isinstance(node, LocalDefine):
        return f"{_ast_to_string(node.lhs, PREC_ARROW)} ← {_ast_to_string(node.rhs, PREC_ARROW)}"
    if isinstance(node, If):
        parts = []
        for i, (test, body) in enumerate(node.branches):
            parts.append(f"{'if' if i == 0 else 'elseif'} {_ast_to_string(test, PREC_OR)} {_block(body, True)}")
        if node.otherwise is not None:
            parts.append(f"else {_block(node.otherwise, True)}")
        return " ".join(parts)
    if isinstance(node, For):
        return f"for {_ast_to_string(node.var)} ∈ {_ast_to_string(node.range)} {_block(node.body, True)}"
    if isinstance(node, While):
        return f"while {_ast_to_string(node.cond, PREC_OR)} {_block(node.body, True)}"
    if isinstance(node, Return):
        return f"return {_ast_to_string(node.expr, PREC_ARROW)}"
    if isinstance(node, Break):
        return "break"
    if isinstance(node, Continue):
        return "continue"
    if isinstance(node, TryCatch):
        return f"try {_block(node.body, True)} catch {_block(node.handler, True)}"
    return _ast_to_string(node)


def _ast_to_string(node: ASTNode, parent_prec: int = 0) -> str:
    if isinstance(node, Program):
        return _block(node, False)

    if isinstance(node, STATEMENTS):
        return _statement_to_string(node)

    if isinstance(node, Str):
        return '"' + node.value + '"'

    if isinstance(node, Range):
        start = _ast_to_string(node.start, PREC_RANGE + 1)
        if node.step is not None:
            start += ", " + _ast_to_string(node.step, PREC_RANGE + 1)
        s = f"{start}..{_ast_to_string(node.end, PREC_RANGE + 1)}"
        return _paren_if_needed(s, PREC_RANGE, parent_prec)

    if isinstance(node, Define):
        lhs = _ast_to_string(node.lhs, PREC_ASSIGN)
        rhs = _ast_to_string(node.rhs, PREC_ASSIGN)
        return f"{lhs} {'≡' if node.is_global else ':='} {rhs}"

    if isinstance(node, SymEval):
        expr = _ast_to_string(node.expr, PREC_ARROW)
        parts = [expr]
        if node.commands and len(node.commands) > 0:
            cmd_strs = []
            for cmd in node.commands:
                if not (len(cmd) == 1 and isinstance(cmd[0], Placeholder)):
                    cmd_strs.append(" ".join(_ast_to_string(item) for item in cmd))
            if cmd_strs:
                parts.append(" | " + ", ".join(cmd_strs))
        if node.result is not None:
            parts.append(" -> " + _ast_to_string(node.result, PREC_ARROW))
        else:
            parts.append(" -> ?")
        return "".join(parts)

    if isinstance(node, Equal):
        lhs = _ast_to_string(node.lhs, PREC_EQUAL)
        rhs = _ast_to_string(node.rhs, PREC_EQUAL)
        return f"{lhs} = {rhs}"

    if isinstance(node, Apply):
        op = node.op
        args = node.args

        if op == "not" and len(args) == 1:
            return _paren_if_needed("¬" + _ast_to_string(args[0], PREC_UNARY), PREC_UNARY, parent_prec)

        if op == "neg" and len(args) == 1:
            if _is_number(args[0]):
                # "-1" is the literal ml:real -1 (what Prime stores for typed
                # numbers); neg applied to a number literal is spelled out.
                return f"neg({_ast_to_string(args[0])})"
            s = "-" + _ast_to_string(args[0], PREC_UNARY)
            return _paren_if_needed(s, PREC_UNARY, parent_prec)

        if op == "scale" and len(args) == 2:
            # Implicit multiplication (2π): juxtaposition of a number and a
            # term that starts with an identifier.
            rhs = _ast_to_string(args[1], PREC_POW)
            if _is_number(args[0]) and not args[0].value.startswith("-") and _starts_with_ident(rhs):
                return _paren_if_needed(_ast_to_string(args[0]) + rhs, PREC_MUL, parent_prec)
            return f"scale({_ast_to_string(args[0])}, {_ast_to_string(args[1])})"

        if op == "sqrt" and len(args) == 1:
            return f"sqrt({_ast_to_string(args[0])})"

        if op == "unitedValue" and len(args) == 2:
            return f"{_ast_to_string(args[0])} {_ast_to_string(args[1])}"

        if op == "nthroot" and len(args) == 2:
            return f"nthroot({_ast_to_string(args[0])}, {_ast_to_string(args[1])})"

        if op == "derivative" and len(args) >= 2:
            if len(args) >= 3:
                return f"derivative({_ast_to_string(args[0])}, {_ast_to_string(args[1])}, {_ast_to_string(args[2])})"
            return f"derivative({_ast_to_string(args[0])}, {_ast_to_string(args[1])})"

        if op == "limit" and len(args) == 3:
            return f"limit({_ast_to_string(args[0])}, {_ast_to_string(args[1])}, {_ast_to_string(args[2])})"

        if op == "integral" and len(args) >= 4:
            if len(args) >= 5:
                return f"integral({_ast_to_string(args[0])}, {_ast_to_string(args[1])}, {_ast_to_string(args[2])}, {_ast_to_string(args[3])}, {_ast_to_string(args[4])})"
            return f"integral({_ast_to_string(args[0])}, {_ast_to_string(args[1])}, {_ast_to_string(args[2])}, {_ast_to_string(args[3])})"

        if op == "lambda" and len(args) == 2:
            return f"lambda({_ast_to_string(args[0])}, {_ast_to_string(args[1])})"

        if op == "parens" and len(args) == 1:
            return f"({_ast_to_string(args[0])})"

        if op in INFIX_OPS and len(args) == 2:
            prec = PRECEDENCE.get(op, PREC_ADD)
            lhs_prec = prec
            rhs_prec = prec
            if op == "pow":
                rhs_prec = PREC_POW_RHS
            else:
                # Everything else is read left to right, so a right operand of
                # the same precedence (a + {b + c}, m * {dv / dt}) needs grouping.
                rhs_prec = prec + 0.01
            lhs = _ast_to_string(args[0], lhs_prec)
            rhs = _ast_to_string(args[1], rhs_prec)
            s = lhs + INFIX_OPS[op] + rhs
            return _paren_if_needed(s, prec, parent_prec)

        if op in INFIX_OPS and len(args) == 1:
            # Unary fallback
            s = INFIX_OPS[op].strip() + _ast_to_string(args[0], PREC_UNARY)
            return _paren_if_needed(s, PREC_UNARY, parent_prec)

        # Generic function call
        arg_strs = ", ".join(_ast_to_string(a) for a in args)
        return f"{op}({arg_strs})"

    if isinstance(node, Id):
        return node.name

    if isinstance(node, Real):
        return node.value

    if isinstance(node, Integer):
        return node.value

    if isinstance(node, Matrix):
        if node.cols == 1:
            # Column vector
            rows = []
            for i in range(node.rows):
                start = i * node.cols
                end = start + node.cols
                row_strs = [_ast_to_string(e) for e in node.elements[start:end]]
                rows.append("[" + ", ".join(row_strs) + "]")
            return "[" + ", ".join(rows) + "]"
        else:
            rows = []
            for i in range(node.rows):
                start = i * node.cols
                end = start + node.cols
                row_strs = [_ast_to_string(e) for e in node.elements[start:end]]
                rows.append("[" + ", ".join(row_strs) + "]")
            return "[" + ", ".join(rows) + "]"

    if isinstance(node, Lambda):
        vars_str = ", ".join(node.vars)
        return f"lambda({vars_str}, {_ast_to_string(node.body)})"

    if isinstance(node, Function):
        vars_str = ", ".join(node.vars)
        return f"{node.name}({vars_str})"

    if isinstance(node, Indexer):
        base = _ast_to_string(node.base, PREC_POSTFIX)
        idxs = ", ".join(_ast_to_string(i) for i in node.indices)
        return f"{base}[{idxs}]"

    if isinstance(node, Placeholder):
        return "_"

    if isinstance(node, Parens):
        return f"({_ast_to_string(node.expr)})"

    if isinstance(node, Command):
        return " ".join(_ast_to_string(item) for item in node.items)

    if isinstance(node, Eval):
        # Numeric evaluation ("x + 1 =", or "H := expr =" for a definition
        # that also shows its value); "= _ km/hr" shows it in those units.
        s = _ast_to_string(node.expr, PREC_EQUAL) + " ="
        if node.unit is not None:
            s += " _ " + _ast_to_string(node.unit, PREC_ADD)
        return s

    return str(node)


def _paren_if_needed(s: str, my_prec: int, parent_prec: int) -> str:
    """Grouping that only precedence requires uses braces. Round parentheses
    are reserved for explicit ml:parens, which Prime displays."""
    if my_prec < parent_prec:
        return f"{{{s}}}"
    return s


def _is_number(node: "ASTNode") -> bool:
    return isinstance(node, (Real, Integer))


def _starts_with_ident(s: str) -> bool:
    return bool(s) and re.match(TOKEN_SPEC_IDENT, s) is not None


# ---------------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------------

# "t.max": a name with a literal subscript (Prime's own input for it)
# Unit names add °, µ and · (°C, µm, ft·lbf).
TOKEN_SPEC_IDENT = r"[A-Za-z_α-ωΑ-Ωπ∞°µ][A-Za-z0-9_'α-ωΑ-Ωπ∞°µ·]*(?:\.[A-Za-z0-9_'α-ωΑ-Ωπ∞°µ]+)?"

TOKEN_SPEC = [
    ("ASSIGN", r":=|≡"),
    ("ARROW", r"->"),
    ("RANGE", r"\.\."),
    ("LARROW", r"←"),
    ("IN", r"∈"),
    ("SEMI", r";"),
    ("STRING", r'"[^"]*"'),
    ("PIPE", r"\|"),
    ("NUMBER", r"\d+(?:\.\d+)?"),
    ("PLACEHOLDER", r"_(?![A-Za-z0-9_'α-ωΑ-Ωπ∞°µ·])"),  # a lone "_"; in_Hg is a name
    ("IDENT", TOKEN_SPEC_IDENT),
    ("OP", r"<=|>=|!=|[+\-*/^=,<>()\[\]{}≤≥≠∧∨¬]"),
    ("SKIP", r"[ \t]+"),
    ("MISMATCH", r"."),
]

TOKEN_RE = re.compile("|".join(f"(?P<{name}>{pattern})" for name, pattern in TOKEN_SPEC))


@dataclass
class Token:
    type: str
    value: str
    pos: int


def tokenize(s: str) -> List[Token]:
    tokens = []
    for mo in TOKEN_RE.finditer(s):
        kind = mo.lastgroup
        value = mo.group()
        pos = mo.start()
        if kind == "SKIP":
            continue
        if kind == "MISMATCH":
            raise SyntaxError(f"Unexpected character {value!r} at position {pos}")
        tokens.append(Token(kind, value, pos))
    tokens.append(Token("EOF", "", len(s)))
    return tokens


# ---------------------------------------------------------------------------
# Parser (recursive descent)
# ---------------------------------------------------------------------------

def _definition_lhs(node: ASTNode) -> ASTNode:
    """``f(x, y) := ...`` defines a function: Prime stores the left side as
    ``ml:function`` with ``boundVars``, not as a call."""
    if (
        isinstance(node, Apply)
        and node.op != "call"
        and node.args
        and all(isinstance(a, Id) for a in node.args)
    ):
        return Function(node.op, [a.name for a in node.args])
    return node


def _sym_eval(expr: ASTNode, commands, result: ASTNode) -> ASTNode:
    """``a -> r =`` evaluates the whole symbolic evaluation (Prime stores
    eval(symEval)); a computed result is never itself evaluated."""
    if isinstance(result, Eval):
        return Eval(SymEval(expr, commands, result.expr))
    return SymEval(expr, commands, result)


class Parser:
    def __init__(self, tokens: List[Token]):
        self.tokens = tokens
        self.pos = 0

    def current(self) -> Token:
        return self.tokens[self.pos]

    def advance(self) -> Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def expect(self, type_: str) -> Token:
        tok = self.current()
        if tok.type != type_:
            raise SyntaxError(f"Expected {type_}, got {tok.type} ({tok.value!r}) at position {tok.pos}")
        return self.advance()

    def parse(self) -> ASTNode:
        node = self.parse_assign()
        if self.current().type != "EOF":
            raise SyntaxError(f"Unexpected token {self.current().value!r} at position {self.current().pos}")
        return node

    def parse_assign(self) -> ASTNode:
        node = self.parse_arrow()
        if self.current().type == "ASSIGN":
            is_global = self.advance().value == "≡"
            rhs = self.parse_assign()
            return Define(_definition_lhs(node), rhs, is_global)
        return node

    def _arrow_result(self) -> ASTNode:
        """What follows "->": nothing means Prime fills in the result."""
        if self.current().type == "EOF":
            return Placeholder()
        return self.parse_arrow()

    def parse_arrow(self) -> ASTNode:
        node = self.parse_range()
        if self.current().type == "ARROW":
            self.advance()
            result = self._arrow_result()
            return _sym_eval(node, None, result)
        return node

    def parse_range(self) -> ASTNode:
        """``a..b``, or ``a, s..b`` with a second value that sets the step."""
        start = self.parse_pipe()
        step = None
        if self.current().type == "OP" and self.current().value == ",":
            saved = self.pos
            self.advance()
            try:
                step = self.parse_pipe()
            except SyntaxError:
                step = None
            if step is None or self.current().type != "RANGE":
                self.pos, step = saved, None  # a list separator, not a stepped range
                return start
        if self.current().type == "RANGE":
            self.advance()
            return Range(start, self.parse_pipe(), step)
        return start

    def parse_logic(self) -> ASTNode:
        """``a ∨ b``, below ``a ∧ b``, below comparisons. ``¬`` binds like unary
        minus, as in Prime: ``¬(x ≠ 5)`` needs its parentheses."""
        node = self.parse_and()
        while self._is_op("∨"):
            self.advance()
            node = Apply("or", [node, self.parse_and()])
        return node

    def parse_and(self) -> ASTNode:
        node = self.parse_equal()
        while self._is_op("∧"):
            self.advance()
            node = Apply("and", [node, self.parse_equal()])
        return node

    def parse_pipe(self) -> ASTNode:
        node = self.parse_logic()
        if self.current().type == "PIPE":
            self.advance()
            commands = []
            while True:
                cmd = self.parse_one_command()
                commands.append(cmd)
                if self.current().type == "OP" and self.current().value == ",":
                    self.advance()
                    continue
                break
            if self.current().type == "ARROW":
                self.advance()
                result = self._arrow_result()
                return _sym_eval(node, commands, result)
            return SymEval(node, commands, None)
        return node

    def parse_one_command(self) -> List[ASTNode]:
        items = []
        if self.current().type == "IDENT":
            items.append(Id(self.advance().value))
        else:
            raise SyntaxError(f"Command must start with an identifier, got {self.current().value!r}")
        # Parse optional expression after keyword (e.g., assume x > 0, solve a b c d)
        if self.current().type not in ("ARROW", "EOF") and \
           not (self.current().type == "OP" and self.current().value in (",", "|")):
            expr = self.parse_equal()
            items.append(expr)
            # Multi-variable solve: collect additional bare identifiers
            if isinstance(expr, Id):
                while self.current().type == "IDENT":
                    items.append(Id(self.advance().value))
        return items

    def _at_end_after_placeholder(self) -> bool:
        tok = self.tokens[self.pos + 1]
        return tok.type in ("EOF", "ARROW", "PIPE", "SEMI") or (tok.type == "OP" and tok.value in (")", "]", "}", ","))

    def _at_expression_end(self) -> bool:
        tok = self.current()
        return tok.type in ("EOF", "ARROW", "PIPE", "SEMI", "RANGE") or (
            tok.type == "OP" and tok.value in (")", "]", "}", ","))

    def parse_equal(self) -> ASTNode:
        node = self.parse_add_sub()
        while self.current().type == "OP" and self.current().value in COMPARISONS:
            op = self.advance().value
            if op == "=" and self._at_expression_end():
                return Eval(node)
            if op == "=" and self.current().type == "PLACEHOLDER" and self.tokens[self.pos + 1].type != "EOF" \
                    and not self._at_end_after_placeholder():
                self.advance()  # "x = _ km/hr": evaluate, shown in these units
                return Eval(node, self.parse_add_sub())
            rhs = self.parse_add_sub()  # left to right: F = m * a = m nests like Prime
            node = Apply(COMPARISONS[op], [node, rhs])
        return node

    def parse_add_sub(self) -> ASTNode:
        node = self.parse_mul_div()
        while self.current().type == "OP" and self.current().value in ("+", "-"):
            op = self.advance().value
            rhs = self.parse_mul_div()
            op_name = "plus" if op == "+" else "minus"
            node = Apply(op_name, [node, rhs])
        return node

    def parse_mul_div(self) -> ASTNode:
        node = self.parse_unary()
        while True:
            if self.current().type == "OP" and self.current().value in ("*", "/"):
                op = self.advance().value
                rhs = self.parse_unary()
                node = Apply("mult" if op == "*" else "div", [node, rhs])
            elif _is_number(node) and self.current().type == "IDENT":
                # "2π", "3x^2": implicit multiplication (ml:scale)
                node = Apply("scale", [node, self.parse_power()])
            else:
                return node

    def parse_unary(self) -> ASTNode:
        if self._is_op("¬"):
            self.advance()
            return Apply("not", [self.parse_unary()])
        if self.current().type == "OP" and self.current().value == "-":
            nxt = self.tokens[self.pos + 1]
            after = self.tokens[self.pos + 2] if nxt.type == "NUMBER" else None
            if nxt.type == "NUMBER" and not (after.type == "OP" and after.value == "^") and after.type != "IDENT":
                # "-1" is a negative literal (ml:real -1), as Prime stores typed numbers
                self.advance()
                self.advance()
                return Real("-" + nxt.value)
            self.advance()
            return Apply("neg", [self.parse_unary()])
        return self.parse_power()

    def parse_power(self) -> ASTNode:
        node = self.parse_postfix()
        if self.current().type == "OP" and self.current().value == "^":
            self.advance()
            rhs = self.parse_unary()  # right-associative; allows 2^-1
            node = Apply("pow", [node, rhs])
        return node

    def parse_postfix(self) -> ASTNode:
        node = self.parse_primary()
        while True:
            if self.current().type == "OP" and self.current().value == "(":
                self.advance()
                args = []
                if self.current().type != "OP" or self.current().value != ")":
                    args.append(self.parse_assign())
                    while self.current().type == "OP" and self.current().value == ",":
                        self.advance()
                        args.append(self.parse_assign())
                self.expect("OP")
                if isinstance(node, Id):
                    node = Apply(node.name, args)
                else:
                    # Function call on expression? unlikely in Mathcad
                    node = Apply("call", [node] + args)
            elif self.current().type == "OP" and self.current().value == "[":
                self.advance()
                indices = []
                indices.append(self.parse_assign())
                while self.current().type == "OP" and self.current().value == ",":
                    self.advance()
                    indices.append(self.parse_assign())
                if not (self.current().type == "OP" and self.current().value == "]"):
                    raise SyntaxError(f"Expected ], got {self.current().value!r}")
                self.advance()
                node = Indexer(node, indices)
            else:
                break
        return node

    def parse_primary(self) -> ASTNode:
        tok = self.current()

        if tok.type == "NUMBER":
            self.advance()
            if "." in tok.value:
                return Real(tok.value)
            return Integer(tok.value)

        if tok.type == "IDENT":
            self.advance()
            return Id(tok.value)

        if tok.type == "PLACEHOLDER":
            self.advance()
            return Placeholder()

        if tok.type == "STRING":
            self.advance()
            return Str(tok.value[1:-1])

        if tok.type == "OP" and tok.value == "(":
            self.advance()
            node = self.parse_assign()
            if self.current().type == "OP" and self.current().value == ")":
                self.advance()
                return Parens(node)
            raise SyntaxError(f"Expected ), got {self.current().value!r} at position {self.current().pos}")

        if tok.type == "OP" and tok.value == "{":
            return self.parse_block(required=False)

        if tok.type == "OP" and tok.value == "[":
            return self.parse_matrix()

        raise SyntaxError(f"Unexpected token {tok.value!r} at position {tok.pos}")

    # -- programs ---------------------------------------------------------

    def _is_op(self, value: str) -> bool:
        return self.current().type == "OP" and self.current().value == value

    def _is_word(self, word: str) -> bool:
        return self.current().type == "IDENT" and self.current().value == word

    def parse_block(self, required: bool) -> ASTNode:
        """``{s1; s2}`` is a program block. Where a block isn't required,
        ``{x}`` is grouping and ``{x;}`` a block of one expression."""
        if not self._is_op("{"):
            raise SyntaxError(f"Expected {{, got {self.current().value!r} at position {self.current().pos}")
        self.advance()
        statements = []
        semicolon = False
        while True:
            statements.append(self.parse_statement())
            if self.current().type == "SEMI":
                semicolon = True
                self.advance()
                if self._is_op("}"):
                    break
                continue
            break
        if not self._is_op("}"):
            raise SyntaxError(f"Expected ; or }}, got {self.current().value!r} at position {self.current().pos}")
        self.advance()
        if not required and not semicolon and len(statements) == 1 and not isinstance(statements[0], STATEMENTS):
            return statements[0]
        return Program([LocalDefine(s.lhs, s.rhs) if isinstance(s, Define) else s for s in statements])

    def parse_statement(self) -> ASTNode:
        tok = self.current()
        if tok.type == "IDENT" and tok.value in ("if", "for", "while", "return", "break", "continue", "try"):
            saved = self.pos
            try:
                return self._keyword_statement(tok.value)
            except SyntaxError:
                self.pos = saved  # e.g. the if(c, a, b) function: an ordinary expression
        node = self.parse_arrow()
        if self.current().type == "LARROW":
            self.advance()
            return LocalDefine(_definition_lhs(node), self.parse_arrow())
        if self.current().type == "ASSIGN":
            self.advance()
            return Define(_definition_lhs(node), self.parse_assign())
        return node

    def _keyword_statement(self, word: str) -> ASTNode:
        self.advance()
        if word == "if":
            branches = [(self.parse_logic(), self.parse_block(required=True))]
            while self._is_word("elseif"):
                self.advance()
                branches.append((self.parse_logic(), self.parse_block(required=True)))
            otherwise = None
            if self._is_word("else"):
                self.advance()
                otherwise = self.parse_block(required=True)
            return If(branches, otherwise)
        if word == "for":
            var = self.parse_primary()
            if self.current().type == "IN" or self._is_word("in"):
                self.advance()
            else:
                raise SyntaxError(f"Expected ∈ in for, got {self.current().value!r}")
            rng = self.parse_range()
            return For(var, rng, self.parse_block(required=True))
        if word == "while":
            return While(self.parse_logic(), self.parse_block(required=True))
        if word == "return":
            return Return(self.parse_arrow())
        if word == "try":
            body = self.parse_block(required=True)
            if not self._is_word("catch"):
                raise SyntaxError(f"Expected catch, got {self.current().value!r}")
            self.advance()
            return TryCatch(body, self.parse_block(required=True))
        if self.current().type != "SEMI" and not self._is_op("}"):
            raise SyntaxError(f"{word} must end a statement")
        return Break() if word == "break" else Continue()

    def parse_matrix(self) -> ASTNode:
        self.expect("OP")  # [
        
        # Check if multi-row (starts with [)
        if self.current().type == "OP" and self.current().value == "[":
            rows = []
            while True:
                self.expect("OP")  # [
                row_items = []
                while not (self.current().type == "OP" and self.current().value == "]"):
                    row_items.append(self.parse_assign())
                    if self.current().type == "OP" and self.current().value == ",":
                        self.advance()
                if not (self.current().type == "OP" and self.current().value == "]"):
                    raise SyntaxError("Expected ]")
                self.advance()
                rows.append(row_items)
                if self.current().type == "OP" and self.current().value == ",":
                    self.advance()
                    continue
                if self.current().type == "OP" and self.current().value == "]":
                    self.advance()
                    break
                raise SyntaxError(f"Expected , or ] in matrix, got {self.current().value!r}")
            
            n_rows = len(rows)
            n_cols = max(len(r) for r in rows) if rows else 0
            elements = []
            for r in rows:
                elements.extend(r)
                while len(r) < n_cols:
                    elements.append(Placeholder())
            return Matrix(n_rows, n_cols, elements)
        else:
            # Single-row matrix
            items = []
            while not (self.current().type == "OP" and self.current().value == "]"):
                items.append(self.parse_assign())
                if self.current().type == "OP" and self.current().value == ",":
                    self.advance()
            if not (self.current().type == "OP" and self.current().value == "]"):
                raise SyntaxError("Expected ]")
            self.advance()
            return Matrix(1, len(items), items)


# ---------------------------------------------------------------------------
# AST -> MathML
# ---------------------------------------------------------------------------

def ast_to_mathml(node: ASTNode) -> etree._Element:
    """Convert an AST node to a MathML element."""
    return _ast_to_mathml(node)


def _make_math(tag: str) -> etree._Element:
    # Bind the "ml" prefix so detached elements serialize like Prime's output
    # (and don't get an auto-generated "ns0" prefix).
    return etree.Element(f"{{{MATH_NS}}}{tag}", nsmap={"ml": MATH_NS})


def _command_el(cmd: List[ASTNode]) -> etree._Element:
    """``ml:command`` for one keyword with its arguments, as Prime nests them:
    ``float`` alone, ``(float 3)``, ``(((solve a) b) c)``."""
    el = _make_math("command")
    if not cmd:
        cmd = [Placeholder()]
    node = _ast_to_mathml(cmd[0])
    for item in cmd[1:]:
        seq = _make_math("sequence")
        seq.append(node)
        seq.append(_ast_to_mathml(item))
        node = seq
    el.append(node)
    return el


def _symbolic_expression(el: etree._Element) -> etree._Element:
    """Prime stores no numeric ``algorithm`` for integrals that are evaluated
    symbolically (the expression of a symEval)."""
    for alg in list(el.iter(f"{{{MATH_NS}}}algorithm")):
        parent = alg.getparent()
        if parent is not None and len(parent) and _local_name(parent[0]) == "integral":
            parent.remove(alg)
    return el


def _wrap(tag: str, *children: etree._Element) -> etree._Element:
    el = _make_math(tag)
    for c in children:
        el.append(c)
    return el


def _ast_to_mathml(node: ASTNode) -> etree._Element:
    if isinstance(node, Str):
        el = _make_math("str")
        el.text = node.value
        el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        return el
    if isinstance(node, Range):
        first = _ast_to_mathml(node.start)
        if node.step is not None:
            first = _wrap("sequence", first, _ast_to_mathml(node.step))
        return _wrap("range", first, _ast_to_mathml(node.end))
    if isinstance(node, Program):
        return _wrap("program", *(_ast_to_mathml(s) for s in node.statements))
    if isinstance(node, LocalDefine):
        return _wrap("localDefine", _ast_to_mathml(node.lhs), _ast_to_mathml(node.rhs))
    if isinstance(node, If):
        el = _make_math("if")
        for i, (test, body) in enumerate(node.branches):
            parts = [_wrap("test", _ast_to_mathml(test)), _wrap("then", _ast_to_mathml(body))]
            if i == 0:
                for part in parts:
                    el.append(part)
            else:
                el.append(_wrap("elseif", *parts))
        if node.otherwise is not None:
            el.append(_wrap("else", _ast_to_mathml(node.otherwise)))
        return el
    if isinstance(node, For):
        return _wrap("for", _ast_to_mathml(node.var), _ast_to_mathml(node.range), _ast_to_mathml(node.body))
    if isinstance(node, While):
        return _wrap("while", _ast_to_mathml(node.cond), _ast_to_mathml(node.body))
    if isinstance(node, Return):
        return _wrap("return", _ast_to_mathml(node.expr))
    if isinstance(node, Break):
        return _make_math("break")
    if isinstance(node, Continue):
        return _make_math("continue")
    if isinstance(node, TryCatch):
        return _wrap("tryCatch", _ast_to_mathml(node.body), _ast_to_mathml(node.handler))

    if isinstance(node, Define):
        el = _make_math("globalDefine" if node.is_global else "define")
        el.append(_ast_to_mathml(node.lhs))
        rhs = node.rhs
        if isinstance(rhs, SymEval):
            sel = _make_math("symEval")
            sel.append(_symbolic_expression(_ast_to_mathml(rhs.expr)))
            for cmd in rhs.commands or [[Placeholder()]]:
                sel.append(_command_el(cmd))
            if rhs.result is not None:
                sr_el = _make_math("symResult")
                sr_el.append(_ast_to_mathml(rhs.result))
                sel.append(sr_el)
            else:
                sr_el = _make_math("symResult")
                sr_el.append(_make_math("placeholder"))
                sel.append(sr_el)
            el.append(sel)
        elif isinstance(rhs, Eval):
            el.append(_ast_to_mathml(rhs))
        else:
            el.append(_ast_to_mathml(rhs))
        return el

    if isinstance(node, SymEval):
        el = _make_math("symEval")
        el.append(_symbolic_expression(_ast_to_mathml(node.expr)))
        for cmd in node.commands or [[Placeholder()]]:
            el.append(_command_el(cmd))
        if node.result is not None:
            sr_el = _make_math("symResult")
            sr_el.append(_ast_to_mathml(node.result))
            el.append(sr_el)
        else:
            sr_el = _make_math("symResult")
            sr_el.append(_make_math("placeholder"))
            el.append(sr_el)
        return el

    if isinstance(node, Equal):
        el = _make_math("apply")
        el.append(_make_math("equal"))
        el.append(_ast_to_mathml(node.lhs))
        el.append(_ast_to_mathml(node.rhs))
        return el

    if isinstance(node, Apply):
        op = node.op
        args = node.args

        if op == "neg" and len(args) == 1:
            el = _make_math("apply")
            el.append(_make_math("neg"))
            el.append(_ast_to_mathml(args[0]))
            return el

        if op == "sqrt" and len(args) == 1:
            el = _make_math("apply")
            el.append(_make_math("nthRoot"))
            el.append(_make_math("placeholder"))
            el.append(_ast_to_mathml(args[0]))
            return el

        if op == "nthroot" and len(args) == 2:
            el = _make_math("apply")
            el.append(_make_math("nthRoot"))
            el.append(_ast_to_mathml(args[0]))
            el.append(_ast_to_mathml(args[1]))
            return el

        if op == "derivative" and len(args) >= 2:
            el = _make_math("apply")
            el.append(_make_math("derivative"))
            lam = _make_math("lambda")
            bv = _make_math("boundVars")
            var_name = args[1].name if isinstance(args[1], Id) else "x"
            bv.append(_id_math(var_name))
            lam.append(bv)
            lam.append(_ast_to_mathml(args[0]))
            el.append(lam)
            deg = _make_math("degree")
            if len(args) >= 3:
                deg.append(_ast_to_mathml(args[2]))
            else:
                deg.append(_make_math("placeholder"))
            el.append(deg)
            return el

        if op == "limit" and len(args) == 3:
            el = _make_math("apply")
            el.append(_make_math("limit"))
            lam = _make_math("lambda")
            bv = _make_math("boundVars")
            var_name = args[1].name if isinstance(args[1], Id) else "x"
            bv.append(_id_math(var_name))
            lam.append(bv)
            lam.append(_ast_to_mathml(args[0]))
            el.append(lam)
            el.append(_ast_to_mathml(args[2]))
            return el

        if op == "integral" and len(args) >= 4:
            el = _make_math("apply")
            el.append(_make_math("integral"))
            # integral(expr, var, lower, upper)
            lam = _make_math("lambda")
            bv = _make_math("boundVars")
            var_name = args[1].name if isinstance(args[1], Id) else "x"
            bv.append(_id_math(var_name))
            lam.append(bv)
            lam.append(_ast_to_mathml(args[0]))
            el.append(lam)
            lb = _make_math("lowerBound")
            lb.append(_ast_to_mathml(args[2]))
            el.append(lb)
            ub = _make_math("upperBound")
            ub.append(_ast_to_mathml(args[3]))
            el.append(ub)
            # Add algorithm placeholder or preserved value
            alg = _make_math("algorithm")
            if len(args) >= 5 and isinstance(args[4], Id):
                alg.text = args[4].name
            else:
                alg.text = "autoSelect-adaptive"
            el.append(alg)
            return el

        if op == "lambda" and len(args) == 2:
            el = _make_math("lambda")
            bv = _make_math("boundVars")
            # args[0] could be an Id or a list of Ids
            if isinstance(args[0], Id):
                bv.append(_id_math(args[0].name))
            elif isinstance(args[0], Apply) and args[0].op == "boundVars":
                for a in args[0].args:
                    bv.append(_ast_to_mathml(a))
            el.append(bv)
            el.append(_ast_to_mathml(args[1]))
            return el

        if op in ("plus", "minus", "mult", "scale", "div", "pow", "not") or op in COMPARISONS.values() \
                or op in ("and", "or"):
            el = _make_math("apply")
            el.append(_make_math(op))
            for a in args:
                el.append(_ast_to_mathml(a))
            return el

        if op == "parens" and len(args) == 1:
            el = _make_math("parens")
            el.append(_ast_to_mathml(args[0]))
            return el

        # Generic apply (function call): several arguments go into one sequence
        el = _make_math("apply")
        el.append(_id_math(op, "KEYWORD" if op in KEYWORD_FUNCTIONS else None))
        target = el
        if len(args) > 1:
            target = _make_math("sequence")
            el.append(target)
        for a in args:
            target.append(_ast_to_mathml(a))
        return el

    if isinstance(node, Id):
        return _id_math(node.name)

    if isinstance(node, Real):
        el = _make_math("real")
        el.text = node.value
        return el

    if isinstance(node, Integer):
        el = _make_math("real")
        el.text = node.value
        return el

    if isinstance(node, Matrix):
        el = _make_math("matrix")
        el.set("rows", str(node.rows))
        el.set("cols", str(node.cols))
        for e in node.elements:
            el.append(_ast_to_mathml(e))
        return el

    if isinstance(node, Lambda):
        el = _make_math("lambda")
        bv = _make_math("boundVars")
        for v in node.vars:
            bv.append(_id_math(v))
        el.append(bv)
        el.append(_ast_to_mathml(node.body))
        return el

    if isinstance(node, Function):
        el = _make_math("function")
        el.append(_id_math(node.name))
        bv = _make_math("boundVars")
        for v in node.vars:
            bv.append(_id_math(v))
        el.append(bv)
        return el

    if isinstance(node, Indexer):
        el = _make_math("apply")
        el.append(_make_math("indexer"))
        el.append(_ast_to_mathml(node.base))
        for i in node.indices:
            el.append(_ast_to_mathml(i))
        return el

    if isinstance(node, Placeholder):
        return _make_math("placeholder")

    if isinstance(node, Parens):
        el = _make_math("parens")
        el.append(_ast_to_mathml(node.expr))
        return el

    if isinstance(node, Command):
        el = _make_math("sequence")
        for item in node.items:
            el.append(_ast_to_mathml(item))
        return el

    if isinstance(node, Eval):
        el = _make_math("eval")
        el.append(_ast_to_mathml(node.expr))
        uo = _make_math("unitOverride")
        uo.append(_ast_to_mathml(node.unit) if node.unit is not None else _make_math("placeholder"))
        el.append(uo)
        return el

    raise ValueError(f"Unknown AST node type: {type(node)}")


XAML_NS = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
PTC_WPF_NS = "clr-namespace:Ptc.Wpf;assembly=Ptc.Core"


def id_name(el: etree._Element) -> str:
    """Name of an ``ml:id``: ``t.max`` for a literal subscript, which Prime
    stores as ``<Span>t<pw:Subscript>max</pw:Subscript></Span>``."""
    span = next((c for c in el if etree.QName(c).localname == "Span"), None)
    if span is None:
        return el.text or ""
    sub = next((c for c in span if etree.QName(c).localname == "Subscript"), None)
    if sub is None:
        return "".join(span.itertext())
    return f"{span.text or ''}.{sub.text or ''}"


# Built-ins Prime resolves only with labels="KEYWORD" (checked in Prime 12:
# unlabeled they are "undefined" or "require the 'keyword' label"). Ordinary
# built-in functions (sin, ln, max, polyroots, ...) resolve without a label.
KEYWORD_FUNCTIONS = {"root", "if", "clear", "maximize", "minimize", "find", "Find",
                     "minerr", "Minerr", "odesolve", "pdesolve"}


def _id_math(name: str, labels: Optional[str] = None) -> etree._Element:
    el = _make_math("id")
    if labels:
        el.set("labels", labels)  # Prime writes labels before xml:space
    base, dot, sub = name.partition(".")
    if dot and base and sub:
        span = etree.SubElement(el, f"{{{XAML_NS}}}Span", nsmap={None: XAML_NS, "pw": PTC_WPF_NS})
        span.text = base
        etree.SubElement(span, f"{{{PTC_WPF_NS}}}Subscript").text = sub
    else:
        el.text = name
    el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return el


# ---------------------------------------------------------------------------
# Convenience wrappers
# ---------------------------------------------------------------------------

def mathml_to_string(elem: etree._Element) -> str:
    """Convert a MathML element to a human-readable string."""
    ast = mathml_to_ast(elem)
    return ast_to_string(ast)


def string_to_mathml(s: str) -> etree._Element:
    """Parse a human-readable math string into MathML."""
    tokens = tokenize(s)
    parser = Parser(tokens)
    ast = parser.parse()
    return ast_to_mathml(ast)


def transfer_integral_algorithms(new: etree._Element, old: etree._Element) -> None:
    """The k-th integral in ``new`` gets the ``algorithm`` of the k-th integral in
    ``old``, or none if that one had none, in place. The notation does not show
    it, and whether Prime stored one depends on the file's history."""
    def integrals(root):
        return [a for a in root.iter(f"{{{MATH_NS}}}apply") if len(a) and _local_name(a[0]) == "integral"]
    alg_tag = f"{{{MATH_NS}}}algorithm"
    for new_int, old_int in zip(integrals(new), integrals(old)):
        for alg in new_int.findall(alg_tag):
            new_int.remove(alg)
        old_alg = old_int.find(alg_tag)
        if old_alg is not None:
            new_int.append(copy.deepcopy(old_alg))


def transfer_id_attributes(new: etree._Element, old: etree._Element) -> None:
    """Copy ``ml:id`` attributes (``labels``, ``label-is-contextual``, ...) from
    ``old`` onto ``new``, in place.

    The text notation does not carry identifier labels, and Prime labels the
    same name differently depending on position. The k-th occurrence of a name
    in ``new`` therefore takes the attributes of the k-th occurrence of that
    name in ``old``. Identifiers that have no counterpart keep the defaults.
    """
    id_tag = f"{{{MATH_NS}}}id"
    old_by_name: dict = {}
    for el in old.iter(id_tag):
        old_by_name.setdefault(id_name(el), []).append(el)
    seen: dict = {}
    for el in new.iter(id_tag):
        name = id_name(el)
        k = seen.get(name, 0)
        seen[name] = k + 1
        candidates = old_by_name.get(name, [])
        if k < len(candidates):
            src = candidates[k]
            el.attrib.clear()
            for key, value in src.attrib.items():
                el.set(key, value)

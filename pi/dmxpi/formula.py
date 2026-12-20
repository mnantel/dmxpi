"""Small formulas for scenes: sums over a fixed set of names, and nothing else.

    sin(t * 2 + x * 6.28) * bass

A formula is read once, checked piece by piece against the short lists below, and turned into
plain functions. It is never run as Python, so a scene that came from somewhere else can do
arithmetic and nothing more: no names but these, no attributes, no text, no loops.

Names:
  t       seconds, running faster or slower with the Energy slider
  beat    beats, as a rising number: the music's while it is followed, else the layer's own rate
  i, n    this light (counting from 0), and how many lights there are
  x       where this light is along the rig, 0 at one end to 1 at the other
  level, bass, mid, high    what the microphone hears, each 0 to 1
  energy  the Energy slider, 0 to 1
  a, b    two sliders of the scene's own, 0 to 1, which it names (see "knobs" in scenedata.py)
  pi

Sums: + - * / % ** (also written ^), brackets, and < > <= >= == != (1 when true, 0 when not).

Functions:
  sin cos abs floor sqrt        as usual (angles in radians)
  frac(a)                       the part after the decimal point
  min(a, b)  max(a, b)  clamp(a, low, high)
  mix(a, b, k)                  from a to b as k goes 0 to 1
  step(edge, a)                 0 below the edge, 1 from it up
  smooth(low, high, a)          0 to 1 between the two, eased
  wave(a)                       0 up to 1 and back, once per whole number
  tri(a)                        the same in straight lines
  pulse(a, decay)               1 at each whole number, falling away after: a thump
  noise(a)                      wanders smoothly between 0 and 1
  rand(a)                       a fixed random number, 0 to 1, for each whole number
  pick(test, a, b)              a when the test is not 0, else b
"""
import ast
import math

MAX_LEN = 200
MAX_PARTS = 80
NAMES = ("t", "beat", "i", "n", "x", "level", "bass", "mid", "high", "energy", "a", "b", "pi")


def _rand(a):
    v = math.sin(math.floor(a) * 127.1 + 311.7) * 43758.5453
    return v - math.floor(v)


def _noise(a):
    k = math.floor(a)
    f = a - k
    f = f * f * (3 - 2 * f)
    return _rand(k) + (_rand(k + 1) - _rand(k)) * f


def _smooth(lo, hi, a):
    if hi == lo:
        return 1.0 if a >= hi else 0.0
    k = min(max((a - lo) / (hi - lo), 0.0), 1.0)
    return k * k * (3 - 2 * k)


FUNCS = {
    "sin": (1, math.sin), "cos": (1, math.cos), "abs": (1, abs), "floor": (1, math.floor),
    "sqrt": (1, lambda a: math.sqrt(a) if a > 0 else 0.0),
    "frac": (1, lambda a: a - math.floor(a)),
    "min": (2, min), "max": (2, max),
    "clamp": (3, lambda a, lo, hi: min(max(a, lo), hi)),
    "mix": (3, lambda a, b, k: a + (b - a) * k),
    "step": (2, lambda edge, a: 1.0 if a >= edge else 0.0),
    "smooth": (3, _smooth),
    "wave": (1, lambda a: .5 - .5 * math.cos(2 * math.pi * a)),
    "tri": (1, lambda a: 1 - abs(2 * (a - math.floor(a)) - 1)),
    "pulse": (2, lambda a, decay: math.exp(-(a - math.floor(a)) * max(decay, 0.0))),
    "noise": (1, _noise), "rand": (1, _rand),
    "pick": (3, lambda test, a, b: a if test else b),
}


def _safe(fn):
    """Sums that cannot be done (dividing by nothing, a number too big) come to 0."""
    def run(*a):
        try:
            v = fn(*a)
        except (ArithmeticError, ValueError):
            return 0.0
        return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else 0.0
    return run


BIN = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
       ast.Div: lambda a, b: a / b, ast.Mod: lambda a, b: a % b, ast.Pow: lambda a, b: a ** b}
CMP = {ast.Lt: lambda a, b: a < b, ast.Gt: lambda a, b: a > b, ast.LtE: lambda a, b: a <= b,
       ast.GtE: lambda a, b: a >= b, ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b}


def build(text):
    """The formula as a function of a dict of the names above. Raises ValueError when it is not one."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("a formula is some sums, such as sin(t) * bass")
    if len(text) > MAX_LEN:
        raise ValueError("a formula is at most %d characters" % MAX_LEN)
    try:
        tree = ast.parse(text.strip().replace("^", "**"), mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise ValueError("that formula cannot be read: check the brackets and signs") from None
    parts = [0]

    def make(node):
        parts[0] += 1
        if parts[0] > MAX_PARTS:
            raise ValueError("that formula is too long")
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            v = float(node.value)
            if not math.isfinite(v):
                raise ValueError("a number in the formula is too big")
            return lambda env: v
        if isinstance(node, ast.Name):
            if node.id not in NAMES:
                raise ValueError("a formula does not know \"%s\"" % node.id[:20])
            if node.id == "pi":
                return lambda env: math.pi
            key = node.id
            return lambda env: env[key]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            a = make(node.operand)
            return (lambda env: -a(env)) if isinstance(node.op, ast.USub) else a
        if isinstance(node, ast.BinOp) and type(node.op) in BIN:
            op, a, b = _safe(BIN[type(node.op)]), make(node.left), make(node.right)
            return lambda env: op(a(env), b(env))
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in CMP:
            op, a, b = CMP[type(node.ops[0])], make(node.left), make(node.comparators[0])
            return lambda env: 1.0 if op(a(env), b(env)) else 0.0
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            if node.func.id not in FUNCS:
                raise ValueError("a formula does not know \"%s()\"" % node.func.id[:20])
            count, fn = FUNCS[node.func.id]
            if len(node.args) != count:
                raise ValueError("%s() takes %d number%s" % (node.func.id, count, "" if count == 1 else "s"))
            fn, args = _safe(fn), [make(a) for a in node.args]
            return lambda env: fn(*[a(env) for a in args])
        raise ValueError("a formula is only numbers, the names it knows, and sums")

    top = make(tree.body)
    return lambda env: top(env)

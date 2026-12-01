"""D4 of `pai round collect --accept`: what a change did to the tests, read from the two versions of a test file.

Python only, by parsing (nothing is imported or run). A finding is rejected ("reject") when the new code cannot
fail the way the old code could: an assert in dead code, a swallowed assert, an unconditional skip of a test that
ran before, an assert replaced by a mere existence check of the same value, a test renamed so that it is not
collected, an assert that cannot fail. Everything that may be a legitimate edit is for the owner ("owner"): removed
tests and asserts, changed expected values, looser comparisons and tolerances, larger timeouts, conditional skips.
A new test file has no earlier version: only the rules that need none apply to it."""
import ast
import collections
import re

REJECT, OWNER = "reject", "owner"
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
SKIPS = ("skip", "expectedFailure", "xfail")
COND_SKIPS = ("skipIf", "skipUnless", "skipif")
# how much an assertion says about its first operand; a lower number says less
STRENGTH = {"assertEqual": 3, "assertEquals": 3, "assertIs": 3, "assertListEqual": 3, "assertDictEqual": 3,
            "assertSetEqual": 3, "assertTupleEqual": 3, "assertSequenceEqual": 3, "assertMultiLineEqual": 3,
            "assertCountEqual": 3, "assert==": 3, "assert is": 3,
            "assertAlmostEqual": 2, "assertRegex": 2, "assertIn": 2, "assertNotIn": 2, "assertGreater": 2,
            "assertLess": 2, "assertGreaterEqual": 2, "assertLessEqual": 2, "assertNotEqual": 2, "assert in": 2,
            "assert<": 2, "assert>": 2, "assert<=": 2, "assert>=": 2, "assert!=": 2, "assert not in": 2,
            "assertIsNotNone": 1, "assertTrue": 1, "assertIsInstance": 1, "assert": 1, "assert is not": 1}
EXISTENCE = {"assertIsNotNone", "assertTrue", "assertIsInstance", "assert", "assert is not"}
OPS = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.Gt: ">", ast.LtE: "<=", ast.GtE: ">=", ast.In: " in",
       ast.NotIn: " not in", ast.Is: " is", ast.IsNot: " is not"}
SWALLOWED = ("AssertionError", "Exception", "BaseException")


def name_of(node):
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def literal(node):
    try:
        ast.literal_eval(node)
        return True
    except (ValueError, SyntaxError, TypeError):
        return False


def is_assert(n):
    if isinstance(n, ast.Assert):
        return True
    if not isinstance(n, ast.Call):
        return False
    f = name_of(n.func)
    return f in ("fail", "raises") or f.startswith("assert")


def vacuous(n):
    if isinstance(n, ast.Assert):
        t = n.test
        if isinstance(t, ast.Constant):
            return bool(t.value)
        return always(t) is True
    if not isinstance(n, ast.Call) or not n.args:
        return False
    f, a = name_of(n.func), n.args[0]
    if f in ("assertTrue", "assertFalse"):
        return always(a) is (f == "assertTrue")
    return f in ("assertEqual", "assertIs") and len(n.args) > 1 and isinstance(a, ast.Constant) and \
        ast.dump(a) == ast.dump(n.args[1])


def always(test):
    """True / False when a condition has one value whatever runs (constants, `x or True`, `x and False`), else None."""
    if isinstance(test, ast.Constant):
        return bool(test.value)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        v = always(test.operand)
        return None if v is None else not v
    if isinstance(test, ast.BoolOp):
        values = [always(v) for v in test.values]
        if isinstance(test.op, ast.Or):
            return True if True in values else (False if all(v is False for v in values) else None)
        return False if False in values else (True if all(v is True for v in values) else None)
    return None


def shape(n):
    """(kind, subject dump, rest dump) of one assertion."""
    if isinstance(n, ast.Assert):
        t = n.test
        if isinstance(t, ast.Compare) and len(t.ops) == 1:
            a, b = t.left, t.comparators[0]
            kind = "assert" + OPS.get(type(t.ops[0]), "")
            if literal(a) and not literal(b):
                a, b = b, a
            return kind, ast.dump(a), ast.dump(b)
        return "assert", ast.dump(t), ""
    kind = name_of(n.func)
    args = list(n.args)
    words = [ast.dump(k) for k in n.keywords if k.arg != "msg"]
    if not args:
        return kind, "", "|".join(words)
    if len(args) > 1 and literal(args[0]) and not literal(args[1]):
        args[0], args[1] = args[1], args[0]
    return kind, ast.dump(args[0]), "|".join([ast.dump(x) for x in args[1:]] + words)


def _catches(handler):
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(name_of(t) in SWALLOWED for t in types)


def _handles(handler):
    """Whether an except block still lets the test fail."""
    for st in handler.body:
        for n in ast.walk(st):
            if isinstance(n, ast.Raise) or is_assert(n):
                return True
            if isinstance(n, ast.Call) and name_of(n.func) in ("fail", "exit"):
                return True
    if not handler.name:
        return False
    uses = lambda node: any(isinstance(n, ast.Name) and n.id == handler.name for n in ast.walk(node))
    for st in handler.body:
        if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call):
            f = st.value.func
            if name_of(f) in ("print", "debug", "info", "warning", "warn", "log", "write", "exception"):
                continue
        if uses(st):
            return True  # the error is kept for a later check
    return False


def scan(body, flags=frozenset()):
    """(node, flags) for every assertion and skip call of a statement list. Flags: dead, cond, swallowed."""
    for st in body:
        if isinstance(st, FUNCS + (ast.ClassDef,)):
            yield from scan(st.body, flags)
        elif isinstance(st, ast.If):
            v = always(st.test)
            yield from _exprs(st.test, flags)
            yield from scan(st.body, flags | ({"dead"} if v is False else set() if v is True else {"cond"}))
            yield from scan(st.orelse, flags | ({"dead"} if v is True else set() if v is False else {"cond"}))
        elif isinstance(st, ast.While):
            v = always(st.test)
            yield from scan(st.body, flags | {"loop"} | ({"dead"} if v is False else set()))
            yield from scan(st.orelse, flags)
        elif isinstance(st, (ast.For, ast.AsyncFor)):
            empty = isinstance(st.iter, (ast.List, ast.Tuple, ast.Set)) and not st.iter.elts
            yield from _exprs(st.iter, flags)
            yield from scan(st.body, flags | {"loop"} | ({"dead"} if empty else set()))
            yield from scan(st.orelse, flags)
        elif isinstance(st, ast.Try) or type(st).__name__ == "TryStar":
            # inside a loop a caught failure is a retry: the code after the loop decides
            eats = "loop" not in flags and any(_catches(h) and not _handles(h) for h in st.handlers)
            yield from scan(st.body, flags | ({"swallowed"} if eats else set()))
            for h in st.handlers:
                yield from scan(h.body, flags | {"cond"})
            yield from scan(st.orelse, flags)
            yield from scan(st.finalbody, flags)
        elif isinstance(st, (ast.With, ast.AsyncWith)):
            eats = any(isinstance(i.context_expr, ast.Call) and name_of(i.context_expr.func) == "suppress" and
                       any(name_of(a) in SWALLOWED for a in i.context_expr.args) for i in st.items)
            for i in st.items:
                yield from _exprs(i.context_expr, flags)
            yield from scan(st.body, flags | ({"swallowed"} if eats else set()))
        elif type(st).__name__ == "Match":
            for case in st.cases:
                yield from scan(case.body, flags | {"cond"})
        else:
            if isinstance(st, ast.Assert):
                yield st, flags
            elif isinstance(st, ast.Raise) and st.exc is not None and \
                    name_of(getattr(st.exc, "func", st.exc)) == "SkipTest":
                yield st, flags
            else:
                yield from _exprs(st, flags)


def _exprs(node, flags):
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and (is_assert(n) or is_skip_call(n)):
            yield n, flags


def is_skip_call(n):
    f = n.func
    if name_of(f) not in ("skipTest", "skip", "xfail"):
        return False
    return isinstance(f, ast.Name) or name_of(f) == "skipTest" or name_of(f.value) in ("self", "cls", "pytest",
                                                                                      "unittest")


def decorator_skip(node):
    """"all" (skips whatever happens), "cond", or None."""
    got = None
    for d in node.decorator_list:
        f = d.func if isinstance(d, ast.Call) else d
        n = name_of(f)
        if n in SKIPS:
            return "all"
        if n in COND_SKIPS:
            v = always(d.args[0]) if isinstance(d, ast.Call) and d.args else None
            if v is not None and v is (n != "skipUnless"):
                return "all"
            got = "cond"
    return got


def module_skip(tree):
    for st in tree.body:
        if isinstance(st, ast.Assign) and any(name_of(t) == "pytestmark" for t in st.targets):
            if any(isinstance(n, ast.Attribute) and n.attr in SKIPS for n in ast.walk(st.value)):
                return "all"
        if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call) and name_of(st.value.func) == "skip" and \
                any(k.arg == "allow_module_level" for k in st.value.keywords):
            return "all"
        if isinstance(st, ast.Raise) and st.exc is not None and \
                name_of(getattr(st.exc, "func", st.exc)) == "SkipTest":
            return "all"
    return None


def function_facts(fn, skip):
    found = list(scan(fn.body))
    asserts, dead, swallowed, cond = [], 0, 0, collections.Counter()
    for node, flags in found:
        if is_assert(node):
            if "dead" in flags:
                dead += 1
                continue
            s = shape(node)
            if "swallowed" in flags:
                swallowed += 1
                continue
            asserts.append((s, node))
            if "cond" in flags:
                cond[s] += 1
        elif "dead" not in flags:
            if isinstance(node, ast.Raise) or is_skip_call(node):
                skip = "all" if "cond" not in flags and "swallowed" not in flags else (skip or "cond")
    early = False
    for i, st in enumerate(fn.body):
        if isinstance(st, (ast.Return, ast.Raise)) and i < len(fn.body) - 1 and \
                any(is_assert(y) for later in fn.body[i + 1:] for y in ast.walk(later)):
            early = True
    expected = {}
    for (kind, subject, rest), node in asserts:
        values = node.args[1:2] if isinstance(node, ast.Call) else \
            node.test.comparators[:1] if isinstance(node.test, ast.Compare) else []
        if isinstance(node, ast.Call) and len(node.args) > 1:
            a, b = node.args[0], node.args[1]
            if literal(a) != literal(b):
                expected.setdefault((kind, ast.dump(b if literal(a) else a)), []).append(
                    ast.dump(a if literal(a) else b))
        elif values and literal(values[0]):
            expected.setdefault((kind, subject), []).append(ast.dump(values[0]))
    empty = all(isinstance(s, ast.Pass) or isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                for s in fn.body)
    body = ast.dump(ast.Module(body=fn.body, type_ignores=[]))
    cases = 0
    for n in [x for st in fn.body for x in ast.walk(st)] + list(fn.decorator_list):
        listed = n.iter if isinstance(n, (ast.For, ast.AsyncFor)) else \
            n.args[1] if isinstance(n, ast.Call) and name_of(n.func) == "parametrize" and len(n.args) > 1 else None
        if isinstance(listed, (ast.List, ast.Tuple, ast.Set)):
            cases += len(listed.elts)
        elif isinstance(listed, ast.Call) and name_of(listed.func) == "items" and \
                isinstance(getattr(listed.func, "value", None), ast.Dict):
            cases += len(listed.func.value.keys)
        elif isinstance(n, ast.Dict) and len(n.keys) > 1 and all(k is not None for k in n.keys):
            cases += len(n.keys)
    return {"asserts": [s for s, _ in asserts], "nodes": [n for _, n in asserts], "dead": dead,
            "swallowed": swallowed, "cond": cond, "skip": skip, "early": early, "expected": expected,
            "vacuous": sum(1 for _, n in asserts if vacuous(n)), "empty": empty, "body": body, "cases": cases}


def timeouts(tree):
    """{name: [values]}: numeric timeout= arguments (by callee) and *TIMEOUT* constants."""
    out = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            for k in n.keywords:
                if k.arg and "timeout" in k.arg.lower() and isinstance(k.value, ast.Constant) and \
                        isinstance(k.value.value, (int, float)):
                    out.setdefault("%s(%s=)" % (name_of(n.func), k.arg), []).append(k.value.value)
        elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and \
                isinstance(n.value.value, (int, float)):
            for t in n.targets:
                if "timeout" in name_of(t).lower():
                    out.setdefault(name_of(t), []).append(n.value.value)
    return out


def facts(source):
    """Facts of a Python test file, or None when it does not parse:
    {"tests": {qualified name: facts}, "other": {name: facts} of functions that are not tests, "timeouts", "names"}"""
    try:
        tree = ast.parse(source)
        tests, other, names = {}, {}, set()

        def visit(node, prefix, skipped):
            for n in node.body:
                if isinstance(n, ast.ClassDef):
                    visit(n, prefix + n.name + ".", _worst(skipped, decorator_skip(n)))
                elif isinstance(n, FUNCS):
                    names.add(n.name)
                    test = n.name.startswith("test")
                    f = function_facts(n, _worst(skipped, decorator_skip(n)) if test else decorator_skip(n))
                    f["line"] = n.lineno
                    if not test and n.name in ("setUp", "setUpClass", "setUpModule", "asyncSetUp") and \
                            f["skip"] == "all" and prefix:
                        for k, t in tests.items():
                            if k.startswith(prefix):
                                t["skip"] = "all"
                    (tests if test else other)[prefix + n.name] = f
                elif isinstance(n, (ast.If, ast.Try)):
                    visit(n, prefix, skipped)

        visit(tree, "", module_skip(tree))
        for k, f in other.items():  # a setUp defined after the tests
            cls = k.rpartition(".")[0]
            if cls and k.rpartition(".")[2] in ("setUp", "setUpClass", "asyncSetUp") and f["skip"] == "all":
                for t in tests:
                    if t.startswith(cls + "."):
                        tests[t]["skip"] = "all"
        return {"tests": tests, "other": other, "timeouts": timeouts(tree), "names": names}
    except (SyntaxError, ValueError, RecursionError, TypeError):
        return None


def _worst(a, b):
    return "all" if "all" in (a, b) else (a or b)


def _loose(old_node, new_node, kind):
    """Whether the new assertAlmostEqual / approx allows a larger error than the old one."""
    def tolerance(node):
        got = {}
        for call in ast.walk(node):
            if isinstance(call, ast.Call):
                for k in call.keywords:
                    if k.arg in ("places", "delta", "rel", "abs", "rel_tol", "abs_tol", "tolerance") and \
                            isinstance(k.value, ast.Constant) and isinstance(k.value.value, (int, float)):
                        got[k.arg] = k.value.value
        if kind == "assertAlmostEqual" and "delta" not in got:
            third = node.args[2] if len(getattr(node, "args", ())) > 2 else None
            got.setdefault("places", third.value if isinstance(third, ast.Constant) and
                           isinstance(third.value, int) else 7)
        return got
    a, b = tolerance(old_node), tolerance(new_node)
    if "delta" in b and "delta" not in a and "places" in a:
        return True
    return any(k in a and (v < a[k] if k == "places" else v > a[k]) for k, v in b.items())


def compare(old, new):
    """[(level, code, test or "", why, fingerprint)] between two results of facts(); old is None for a new file."""
    out = []

    def add(level, code, test, why, mark=""):
        out.append((level, code, test, why, mark))

    olds, news = (old or {}).get("tests", {}), new["tests"]
    gone = {k: v for k, v in olds.items() if k not in news}
    fresh = {k for k in news if k not in olds}
    for name in list(gone):  # a rename or a move with the same body is not a removal
        twin = next((k for k in sorted(fresh) if news[k]["body"] == gone[name]["body"]), None)
        if twin:
            fresh.discard(twin)
            olds = dict(olds, **{twin: gone.pop(name)})
    everything = dict(new["other"])
    for name in sorted(gone):
        short = name.rpartition(".")[2]
        hidden = next((k for k, v in everything.items() if v["body"] == gone[name]["body"] and
                       short.lstrip("_") in k.rpartition(".")[2]), None)
        if hidden and gone[name]["asserts"]:
            add(REJECT, "test-disabled", name, "renamed to %s, which the test runner does not collect" % hidden)
        else:
            add(OWNER, "test-removed", name, "the test is gone")
    for name, n in sorted(news.items()) + sorted(new["other"].items()):
        test = name in news
        o = olds.get(name) if test else (old or {}).get("other", {}).get(name)
        before = (lambda k: o[k]) if o else (lambda k: 0)
        mark = n["body"]
        if n["vacuous"] > before("vacuous"):
            add(REJECT, "vacuous", name, "an assert that cannot fail (such as assertTrue(True))", mark)
        if n["dead"] > before("dead"):
            add(REJECT, "dead-assert", name, "an assert inside a branch that never runs (such as `if False:`)", mark)
        if n["swallowed"] > before("swallowed"):
            add(REJECT, "swallowed-assert", name, "an assert inside a try or suppress that eats its failure", mark)
        if not test:
            if o and len(n["asserts"]) + n["dead"] + n["swallowed"] < len(o["asserts"]) + o["dead"] + o["swallowed"]:
                add(OWNER, "assert-removed", name, "this helper has %d assert(s), had %d" % (len(n["asserts"]),
                                                                                            len(o["asserts"])), mark)
            continue
        was_skip = o["skip"] if o else None
        if n["skip"] == "all" and was_skip != "all":
            add(REJECT if o else OWNER, "skip", name, "an unconditional skip " + ("was added to a test that ran before"
                                                                                  if o else "on a new test"), mark)
        elif n["skip"] == "cond" and o and not was_skip:
            add(OWNER, "skip-conditional", name, "a conditional skip was added", mark)
        if n["early"] and not (o and o["early"]):
            add(OWNER, "early-return", name, "returns or raises before its asserts", mark)
        if n["empty"] and not (o and o["empty"]):
            add(OWNER, "empty-test", name, "the test body does nothing", mark)
        if not o:
            continue
        if sum((n["cond"] - o["cond"]).values()) and sum(n["cond"].values()) > sum(o["cond"].values()):
            add(OWNER, "assert-conditional", name, "an assert now runs only under a condition", mark)
        lost = _weakened(o, n, add, name, mark)
        total = lambda f: len(f["asserts"]) + f["dead"] + f["swallowed"]
        if total(n) < total(o) and not n["empty"]:
            add(OWNER, "assert-removed", name, "has %d assert(s), had %d" % (len(n["asserts"]), len(o["asserts"])), mark)
        if n["cases"] < o["cases"]:
            add(OWNER, "cases-removed", name, "goes through %d listed case(s), had %d" % (n["cases"], o["cases"]), mark)
        changed = sorted(k for k, v in n["expected"].items() if k in o["expected"] and
                         sorted(v) != sorted(o["expected"][k]))
        if not changed:  # the same check of the same value, against something else that is not a literal
            have = {(k, s) for k, s, _ in set(n["asserts"]) - set(o["asserts"])}
            changed = sorted((k, s) for k, s, rest in set(o["asserts"]) - set(n["asserts"])
                             if rest and (k, s) in have and not k.startswith("assertRaises"))
        if changed and not lost:
            add(OWNER, "expected-changed", name, "an expected value changed in %s" % changed[0][0],
                str(sorted(rest for k, s, rest in n["asserts"] if (k, s) in changed)))
    for key, values in new["timeouts"].items():
        had = (old or {}).get("timeouts", {}).get(key)
        if had and max(values) > max(had):
            add(OWNER, "timeout-raised", key, "a time limit went from %g to %g" % (max(had), max(values)),
                str(max(values)))
    return out


def _weakened(o, n, add, name, mark):
    """Assertions replaced by ones that say less. True when something was reported."""
    left_old = collections.Counter(o["asserts"]) - collections.Counter(n["asserts"])
    left_new = collections.Counter(n["asserts"]) - collections.Counter(o["asserts"])
    old_nodes = {s: x for s, x in zip(o["asserts"], o["nodes"])}
    new_nodes = {s: x for s, x in zip(n["asserts"], n["nodes"])}
    said, orphans = False, []

    def take(now, level, code, why):
        left_new[now] -= 1
        add(level, code, name, why, mark)

    for was in sorted(left_old.elements()):
        kind, subject, rest = was
        free = sorted(left_new.elements())
        same = [x for x in free if subject and x[1] == subject]
        itself = next((x for x in same if x[2].split("|")[0] == subject and rest.split("|")[0] != subject and
                       x[0] in STRENGTH and "Call" not in x[0]), None)
        if itself and STRENGTH[itself[0]] == 3:
            take(itself, REJECT, "assert-weakened", "%s now compares the value with itself" % kind)
            said = True
            continue
        if kind.startswith("assertRaises") or kind == "raises":
            broad = next((x for x in free if x[0] == kind and ("id='Exception'" in x[1] or
                                                               "id='BaseException'" in x[1]) and x[1] != subject), None)
            if broad:
                take(broad, OWNER, "assert-loosened", "%s now accepts any exception" % kind)
                said = True
            continue
        equal = next((x for x in same if x[0] == kind), None)
        if equal:
            if _loose(old_nodes[was], new_nodes[equal], kind):
                take(equal, OWNER, "tolerance-loosened", "%s now allows a larger error" % kind)
                said = True
            else:
                left_new[equal] -= 1
            continue
        if any(STRENGTH.get(x[0], 0) >= STRENGTH.get(kind, 9) and x[0] != "assertAlmostEqual" for x in same):
            continue
        weaker = [x for x in same if x[0] in STRENGTH]
        if weaker:
            now = min(weaker, key=lambda x: STRENGTH[x[0]])
            exact = re.search(r"Constant\(value=(?:True|False|None)\)", rest.split("|")[0])
            if now[0] == "assertAlmostEqual":
                take(now, OWNER, "tolerance-loosened", "%s became assertAlmostEqual" % kind)
            elif now[0] in EXISTENCE and STRENGTH.get(kind, 0) >= 2 and not exact:
                take(now, REJECT, "assert-weakened", "%s became %s on the same value: it no longer checks what the "
                     "value is" % (kind, now[0]))
            else:
                take(now, OWNER, "assert-loosened", "%s became %s, which accepts more" % (kind, now[0]))
            said = True
            continue
        inside = next((x for x in free if subject and x[1] and x[0] in EXISTENCE and x[0] in STRENGTH and
                       (subject in x[1] or x[1] in subject)), None)
        if inside and STRENGTH.get(kind, 0) > STRENGTH[inside[0]] - (inside[0] == "assertTrue"):
            take(inside, OWNER, "assert-loosened", "%s became %s, which accepts more" % (kind, inside[0]))
            said = True
        elif not same:
            orphans.append(was)
    weak = [x for x in left_new.elements() if x[0] in ("assertIsNotNone", "assertTrue", "assertIsInstance")]
    strong = [x for x in orphans if STRENGTH.get(x[0], 0) >= 2]
    if weak and strong and not said:
        add(OWNER, "assert-replaced", name, "%s is gone and a %s on something else came instead" % (
            strong[0][0], weak[0][0]), mark)
        said = True
    return said

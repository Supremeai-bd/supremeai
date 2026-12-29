#!/usr/bin/env python3
"""telemetry_attr_guard.py — span-attribute call-site census guard (issue #1012, AC5).

বাংলা: মূল নীতি — কোনো span attribute চুপচাপ ড্রপ হতে পারবে না। প্রতিটি
production call-site (``core/`` ও ``gateway/``) থেকে AST দিয়ে span-attribute
key সংগ্রহ করা হয় এবং প্রতিটি key-এর ``keep``/``drop`` শ্রেণিবিন্যাস
``config/ci/telemetry_attribute_policy.json``-এ ঘোষিত থাকতে হবে। সাথে:

- **wiring check** — ঘোষণা আর ``core/observability/attr_policy.py``-এর আসল
  আচরণ মিলতে হবে: ``keep``-ঘোষিত key generic পলিসিতে টিকবে, ``drop``-ঘোষিত key
  ড্রপ হবে, ``genai_allowlist``-এর প্রতিটি নাম genai পলিসিতে টিকবে।
- **genai SSOT cross-check** — JSON-এর ``genai_allowlist`` আর
  ``genai_attrs.GENAI_ATTR_MAP``-এর canonical মান হুবহু সমান (drift = লাল)।
- **dynamic key fail-closed** — আক্ষরিক না-হওয়া key (unresolved variable,
  অজানা expression) census-ই ব্যর্থ করবে; ঘোষণা বা refactor ছাড়া পথ নেই।

CLI: ``--check`` (production tree) · ``--self-test`` (hermetic নিশ্চিত-নেতিমক
প্রমাণ)। Exit: 0 সবুজ, 1 লাল, 2 কাঠামোগত ত্রুটি।
"""

from __future__ import annotations

import ast
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_JSON = REPO_ROOT / "config" / "ci" / "telemetry_attribute_policy.json"
SCAN_ROOTS = ("apps/core", "apps/gateway")

# বাংলা: পলিসি-স্তরের নিজস্ব plumbing অব্যাহতি — telemetry.py-র
# ``self._span.set_attribute(sanitized)`` / ``start_as_current_span(...,
# attributes=apply_policy(...))`` হলো enforcement বাস্তবায়ন, call-site নয়;
# সেখানে কেবল পলিসি-পরবর্তী ডেটা যায় (canary টেস্ট + export sanitizer প্রমাণ)।
# census অন্য সব production call-site ধরে — ঘোষণা ছাড়া কোনো key পাস করবে না।
EXEMPT_FILES = {
    "apps/core/observability/telemetry.py",
}

# বাংলা: census-এ যে এন্ট্রি-পয়েন্টগুলোর attributes keyword পড়া হয় (trace helpers)。
TRACE_HELPERS = frozenset({"trace_span", "trace_genai_span", "trace_agent_step"})


# ─── census ──────────────────────────────────────────────────────────────────


def _keys_from_dict(node: ast.Dict | None, rel: str = "") -> tuple[tuple[str, ...], tuple[str, ...], list[str]]:
    """বাংলা: dict literal থেকে (literal keys, prefix keys, fail-closed ত্রুটি)।"""
    keys: list[str] = []
    prefixes: list[str] = []
    problems: list[str] = []
    if node is None:
        return (), (), problems
    for k in node.keys:
        if k is None:
            # বাংলা: {**spread} — বিস্তারিত key স্থিরভাবে জানা যায় না → fail-closed
            problems.append(f"{rel}: dict-unpack (**expr) key — স্থিরভাবে জানা যায় না (fail-closed)")
        elif isinstance(k, ast.Constant) and isinstance(k.value, str):
            keys.append(k.value)
        elif isinstance(k, ast.JoinedStr):
            lead = k.values[0] if k.values else None
            if isinstance(lead, ast.Constant) and isinstance(lead.value, str) and lead.value:
                prefixes.append(lead.value)
            else:
                problems.append(f"{rel}: f-string key-এর leading segment নেই (fail-closed)")
        else:
            problems.append(f"{rel}: dict key আক্ষরিক str নয়: {ast.dump(k)[:60]} (fail-closed)")
    return tuple(keys), tuple(prefixes), problems


def _prefix_from_joined(node: ast.JoinedStr) -> tuple[str | None, list[str]]:
    """বাংলা: f-string এর প্রথম স্থায়ী অংশকে dynamic prefix ধরা হয় (f"trending.{idx}" → "trending.")।"""
    lead = node.values[0] if node.values else None
    if isinstance(lead, ast.Constant) and isinstance(lead.value, str) and lead.value:
        return lead.value, []
    return None, ["f-string key-এর leading segment নেই (fail-closed)"]


class _VarFacts:
    """বাংলা: এক ভেরিয়েবলের dict-তথ্য — lazy রেকর্ড, ভোগের মুহূর্তে মূল্যায়ন।

    কেন lazy: ফাইলের অন্য সব dict (enum key, অসম্পর্কিত কাঠামো) span-attribute
    নয় — সেগুলো census-কে বাঁধবে না। সমস্যা কেবল তখনই, যখন কোনো trace-helper
    বা set_attributes ওই var-কে attributes হিসেবে খায় আর key স্থিরভাবে জানা
    যায় না (spread, enum key, non-literal subscript)।
    """

    def __init__(self) -> None:
        self.dicts: list[ast.Dict | None] = []  # পরপর assign = প্রতিস্থাপন শৃঙ্খল; None = অজানা উৎস
        self.subscripts: list[ast.AST] = []     # attributes["k"] = … এর slice nodes


class _Census(ast.NodeVisitor):
    """বাংলা: ফাইল-ভিত্তিক census — function scope-ভিত্তিক lazy var-dict resolution সহ।

    রেকর্ড: literal keys, dynamic prefixes, subscript-append key
    (``attributes["provider"] = …``), এবং fail-closed unresolved তালিকা।
    """

    def __init__(self, rel: str) -> None:
        self.rel = rel
        self.keys: set[str] = set()
        self.prefixes: set[str] = set()
        self.problems: list[str] = []
        # বাংলা: scope-stack — প্রতিটি function (বা module) scope-এ var → _VarFacts
        self._scopes: list[dict[str, _VarFacts]] = [{}]

    # ── scope helpers ──
    def _enter(self, node: ast.AST) -> None:
        self._scopes.append({})

    def _leave(self) -> None:
        self._scopes.pop()

    def _record_assign(self, target: ast.AST, value: ast.AST, lineno: int) -> None:
        scope = self._scopes[-1]
        # বাংলা: attributes = {...} বা attributes = build() — নীরবে রেকর্ড
        if isinstance(target, ast.Name):
            facts = scope.setdefault(target.id, _VarFacts())
            facts.dicts.append(value if isinstance(value, ast.Dict) else None)
            return
        # বাংলা: attributes["k"] = … — Subscript-append (নীরবে রেকর্ড)
        if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
            facts = scope.setdefault(target.value.id, _VarFacts())
            facts.subscripts.append(target.slice)

    def visit_Assign(self, node: ast.Assign) -> None:
        for t in node.targets:
            self._record_assign(t, node.value, node.lineno)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self._record_assign(node.target, node.value, node.lineno)
        self.generic_visit(node)

    # ── call sites ──
    def _consume_var(self, name: str, lineno: int) -> None:
        """বাংলা: attributes=<var> ভোগ — রেকর্ড থেকে key মূল্যায়ন (fail-closed)।"""
        scope = self._scopes[-1]
        facts = scope.get(name)
        if facts is None or not facts.dicts:
            self.problems.append(
                f"{self.rel}:{lineno}: attributes variable '{name}' dict literal হিসেবে মেলেনি (fail-closed)"
            )
            return
        last = facts.dicts[-1]
        if last is None:
            self.problems.append(
                f"{self.rel}:{lineno}: attributes variable '{name}'-এর dict আক্ষরিক নয় (বিল্ড-ফাংশন/comprehension — fail-closed)"
            )
        else:
            keys, prefixes, probs = _keys_from_dict(last, f"{self.rel}:{lineno}")
            self.keys.update(keys)
            self.prefixes.update(prefixes)
            self.problems.extend(probs)
        # বাংলা: subscript-append — Constant str slice হলে key, নইলে fail-closed
        for sl in facts.subscripts:
            if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
                self.keys.add(sl.value)
            else:
                self.problems.append(
                    f"{self.rel}:{lineno}: '{name}[…]'-এর slice আক্ষরিক str নয় (fail-closed)"
                )

    def _attr_keys(self, val: ast.AST, lineno: int = 0) -> None:
        if isinstance(val, ast.Dict):
            keys, prefixes, probs = _keys_from_dict(val, f"{self.rel}:{lineno}")
            self.keys.update(keys)
            self.prefixes.update(prefixes)
            self.problems.extend(probs)
            return
        if isinstance(val, ast.Name):
            self._consume_var(val.id, lineno)
            return
        self.problems.append(
            f"{self.rel}:{lineno}: attributes আক্ষরিক dict/variable নয়: {type(val).__name__} (fail-closed)"
        )

    def _set_attribute_call(self, node: ast.Call) -> None:
        if not node.args:
            self.problems.append(f"{self.rel}:{node.lineno}: set_attribute args খালি (fail-closed)")
            return
        arg0 = node.args[0]
        if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
            self.keys.add(arg0.value)
        elif isinstance(arg0, ast.JoinedStr):
            prefix, probs = _prefix_from_joined(arg0)
            if prefix:
                self.prefixes.add(prefix)
            self.problems.extend(probs)
        else:
            self.problems.append(
                f"{self.rel}:{node.lineno}: set_attribute key আক্ষরিক নয়: {type(arg0).__name__} (fail-closed)"
            )

    def visit_Call(self, node: ast.Call) -> None:
        fn = node.func
        if isinstance(fn, ast.Attribute):
            if fn.attr == "set_attribute":
                self._set_attribute_call(node)
            elif fn.attr == "set_attributes" and node.args:
                self._attr_keys(node.args[0], node.lineno)
        elif isinstance(fn, ast.Name) and fn.id in TRACE_HELPERS:
            for kw in node.keywords:
                if kw.arg == "attributes":
                    self._attr_keys(kw.value, node.lineno)
        self.generic_visit(node)

    # ── function scope tracking ──
    def _function(self, node) -> None:  # type: ignore[no-untyped-def]
        self._enter(node)
        for stmt in ast.iter_child_nodes(node):
            self.visit(stmt)
        self._leave()

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function


def census_file(path: Path, rel: str) -> tuple[set[str], set[str], list[str]]:
    """বাংলা: এক ফাইলের (keys, prefixes, problems)।"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError) as exc:
        return set(), set(), [f"{rel}: পড়া/পার্স ব্যর্থ: {exc}"]
    c = _Census(rel)
    c.visit(tree)
    return c.keys, c.prefixes, c.problems


def census_tree(root: Path, scan_roots: tuple[str, ...] = SCAN_ROOTS) -> tuple[set[str], set[str], list[str]]:
    """বাংলা: production tree-এর সম্পূর্ণ census (fail-closed সমস্যাসহ)।"""
    keys: set[str] = set()
    prefixes: set[str] = set()
    problems: list[str] = []
    for top in scan_roots:
        base = root / top
        if not base.is_dir():
            continue
        for py in sorted(base.rglob("*.py")):
            rel = str(py.relative_to(root)).replace("\\", "/")
            if "__pycache__" in py.parts or rel in EXEMPT_FILES:
                continue
            k, p, probs = census_file(py, rel)
            keys |= k
            prefixes |= p
            problems.extend(probs)
    return keys, prefixes, problems


# ─── policy JSON ─────────────────────────────────────────────────────────────


def load_policy(path: Path) -> tuple[dict[str, dict], list[dict], list[str], list[str]]:
    """বাংলা: policy JSON → (keys, dynamic_prefixes, genai_allowlist, ত্রুটি)।"""
    problems: list[str] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [], [], [f"policy JSON পড়া যায়নি: {exc}"]
    if data.get("schema") != 1:
        problems.append("policy JSON schema অজানা (schema=1 প্রত্যাশিত)")
    keys = data.get("keys", {})
    prefixes = data.get("dynamic_prefixes", [])
    genai = data.get("genai_allowlist", [])
    if not isinstance(keys, dict) or not isinstance(prefixes, list) or not isinstance(genai, list):
        problems.append("policy JSON কাঠামো ভুল (keys/dynamic_prefixes/genai_allowlist)")
        keys, prefixes, genai = {}, [], []
    for k, v in keys.items():
        cls = (v or {}).get("class")
        if cls not in ("keep", "drop"):
            problems.append(f"key '{k}'-এর class অবৈধ: {cls!r} (keep/drop প্রত্যাশিত)")
    for entry in prefixes:
        if not isinstance(entry, dict) or not entry.get("prefix") or entry.get("class") not in ("keep", "drop"):
            problems.append(f"dynamic_prefixes এন্ট্রি অবৈধ: {entry!r}")
    return keys, prefixes, [str(g) for g in genai], problems


# ─── wiring check (আসল পলিসি-স্তরের সাথে মিল) ────────────────────────────────


def wiring_check(
    declared: dict[str, dict],
    prefixes: list[dict],
    genai_allowlist: list[str],
    genai_names: set[str],
) -> list[str]:
    """বাংলা: ঘোষণা vs attr_policy-র আসল আচরণ — মিল না হলে সমস্যার তালিকা।"""
    problems: list[str] = []
    try:
        from apps.core.observability.attr_policy import apply_policy  # noqa: E402
    except Exception as exc:  # pragma: no cover
        return [f"attr_policy import ব্যর্থ: {exc}"]

    # বাংলা: প্রতিটি ঘোষিত key-এর জন্য scalar probe — keep মানে টিকবে, drop মানে ড্রপ হবে।
    for key, meta in sorted(declared.items()):
        cls = (meta or {}).get("class")
        clean, dropped = apply_policy("generic", {key: "probe"})
        if cls == "keep" and key not in clean:
            problems.append(f"wiring: '{key}' keep-ঘোষিত কিন্তু generic পলিসি ড্রপ করে (dropped_keys={dropped})")
        if cls == "drop" and key in clean:
            problems.append(f"wiring: '{key}' drop-ঘোষিত কিন্তু generic পলিসি পাস করায়")
    # বাংলা: prefix-ও একই নিয়মে (probe মান prefix-এর মধ্যে পড়ে এমন নমুনা)।
    for entry in prefixes:
        cls = entry.get("class")
        sample = f"{entry.get('prefix', '')}probe0"
        clean, dropped = apply_policy("generic", {sample: "probe"})
        if cls == "keep" and sample not in clean:
            problems.append(f"wiring: prefix '{entry.get('prefix')}' keep-ঘোষিত কিন্তু নমুনা '{sample}' ড্রপ হয়")
        if cls == "drop" and sample in clean:
            problems.append(f"wiring: prefix '{entry.get('prefix')}' drop-ঘোষিত কিন্তু নমুনা '{sample}' পাস করে")
    # বাংলা: genai allowlist — genai পলিসিতে প্রতিটি নাম টিকবে।
    for name in genai_allowlist:
        clean, _ = apply_policy("genai", {name: "probe"})
        if name not in clean:
            problems.append(f"wiring: genai_allowlist '{name}' genai পলিসিতে টিকে নেই")
    # বাংলা: SSOT cross-check — JSON-এর তালিকা আর genai_attrs.MAP হুবহু সমান।
    if set(genai_allowlist) != genai_names:
        only_json = sorted(set(genai_allowlist) - genai_names)
        only_map = sorted(genai_names - set(genai_allowlist))
        problems.append(
            f"genai SSOT drift — JSON-এ শুধু {only_json}, MAP-এ শুধু {only_map} (দুই তালিকা হুবহু সমান হতে হবে)"
        )
    return problems


def _genai_map_names() -> set[str]:
    """বাংলা: genai_attrs.MAP-এর canonical মান (--check মোডে আসল মডিউল থেকে)।"""
    from apps.core.observability.genai_attrs import GENAI_ATTR_MAP

    return set(GENAI_ATTR_MAP.values())


# ─── check ───────────────────────────────────────────────────────────────────


def run_check(root: Path, quiet_ok: bool = False, genai_names: set[str] | None = None) -> int:
    """বাংলা: production census + policy + wiring — সব মিললে 0, নইলে 1।

    ``genai_names=None`` মানে আসল genai_attrs.MAP থেকে; self-test fixture নিজের
    নাম-সেট পাঠায় (hermetic)।
    """
    structural = 0
    if not (root / "config" / "ci" / "telemetry_attribute_policy.json").exists():
        print("telemetry_attr_guard: policy JSON নেই — কাঠামোগত ত্রুটি", file=sys.stderr)
        return 2
    # বাংলা: attr_policy/genai_attrs সবসময় আসল REPO_ROOT থেকে আমদানি হয় —
    # self-test-এর hermetic fixture root দিয়ে নয় (fixture কেবল census/policy-র জন্য)।
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    declared, prefixes, genai_allowlist, policy_problems = load_policy(root / "config" / "ci" / "telemetry_attribute_policy.json")
    census_keys, census_prefixes, census_problems = census_tree(root)
    if genai_names is None:
        try:
            genai_names = _genai_map_names()
        except Exception as exc:
            genai_names = set()
            policy_problems.append(f"genai_attrs import ব্যর্থ: {exc}")

    problems: list[str] = []
    problems.extend(policy_problems)
    problems.extend(census_problems)
    # বাংলা: fail-closed census সমস্যা মানেই লাল (dynamic পথ ঘোষণা ছাড়া চলবে না)।
    declared_prefixes = tuple(e.get("prefix", "") for e in prefixes)
    for key in sorted(census_keys - set(declared)):
        # বাংলা: literal key কোনো ঘোষিত prefix-এর অধীনে পড়লে সেটাও ঘোষণাই।
        if any(key.startswith(p) for p in declared_prefixes):
            continue
        problems.append(f"census: key '{key}' policy JSON-এ অঘোষিত (keys-এ keep/drop লিখুন)")
    for pre in sorted(census_prefixes):
        if not any(pre.startswith(e.get("prefix", "")) or pre == e.get("prefix") for e in prefixes) and pre not in declared:
            problems.append(f"census: dynamic prefix '{pre}' policy JSON-এ অঘোষিত (dynamic_prefixes লিখুন)")
    problems.extend(wiring_check(declared, prefixes, genai_allowlist, genai_names))

    if problems:
        print(f"telemetry_attr_guard: {len(problems)} problem(s)", file=sys.stderr)
        for p in problems:
            print(f"  ✗ {p}", file=sys.stderr)
        return 1
    if not quiet_ok:
        print(
            f"telemetry_attr_guard: OK — census keys {len(census_keys)}, prefixes {len(census_prefixes)}, "
            f"declared {len(declared)}, genai {len(genai_allowlist)}; wiring + SSOT মিলেছে"
        )
    return 0


# ─── self-test (hermetic, নিশ্চিত-নেতিমক) ────────────────────────────────────

FIXTURE_SITES = '''# বাংলা: self-test fixture — জানা call-site সেট
span.set_attribute("alpha.key", 1)            # keep
span.set_attribute("http.url", "https://x/")  # drop
span.set_attribute(f"pre.{idx}", 2)           # dynamic prefix "pre." (JoinedStr)

def handler():
    attributes = {"beta.k": 1, "gamma.k": 2}   # var dict
    attributes["delta.k"] = 3                  # subscript append
    trace_span("s", attributes=attributes)
'''
FIXTURE_POLICY = {
    "schema": 1,
    "_comment": "self-test fixture",
    "keys": {
        "alpha.key": {"class": "keep", "why": "fixture"},
        "http.url": {"class": "drop", "why": "fixture"},
        "beta.k": {"class": "keep", "why": "fixture"},
        "gamma.k": {"class": "keep", "why": "fixture"},
        "delta.k": {"class": "keep", "why": "fixture"},
    },
    "dynamic_prefixes": [{"prefix": "pre.", "class": "keep", "why": "fixture"}],
    "genai_allowlist": ["gen_ai.request.model"],
}
FIXTURE_GENAI = {"gen_ai.request.model"}


def _fixture_tree() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="attr_guard_selftest_"))
    (tmp / "apps" / "core").mkdir(parents=True)
    (tmp / "apps" / "core" / "sites.py").write_text(FIXTURE_SITES, encoding="utf-8")
    (tmp / "config" / "ci").mkdir(parents=True)
    (tmp / "config" / "ci" / "telemetry_attribute_policy.json").write_text(
        json.dumps(FIXTURE_POLICY, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return tmp


def _mutated(policy_mutator) -> int:  # type: ignore[no-untyped-def]
    """বাংলা: fixture-এর JSON বদলে --check চালিয়ে exit code — নেতিমক প্রমাণ।"""
    tmp = _fixture_tree()
    try:
        data = json.loads((tmp / "config" / "ci" / "telemetry_attribute_policy.json").read_text(encoding="utf-8"))
        policy_mutator(data)
        (tmp / "config" / "ci" / "telemetry_attribute_policy.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return run_check(tmp, quiet_ok=True, genai_names=set(FIXTURE_GENAI))
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)


def run_self_test() -> int:
    """বাংলা: hermetic প্রমাণ — positive সবুজ, চারটি ইচ্ছাকৃত ভাঙা কেস লাল হয় কি না।"""
    failures: list[str] = []

    def expect(label: str, ok: bool) -> None:
        if not ok:
            failures.append(label)

    # positive: ঘোষিত census + wiring মিল → 0
    tmp = _fixture_tree()
    try:
        rc = run_check(tmp, quiet_ok=True, genai_names=set(FIXTURE_GENAI))
        expect("positive fixture লাল হয়েছে (সবুজ প্রত্যাশিত)", rc == 0)
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)

    # negative 1: অঘোষিত key → লাল
    def undeclared(d):  # type: ignore[no-untyped-def]
        d["keys"].pop("gamma.k")

    expect("negative-1 (অঘোষিত key) ধরা পড়েনি", _mutated(undeclared) == 1)

    # negative 2: keep-ঘোষিত key আসলে ড্রপ হয় (http.url → keep ভুল ঘোষণা) → লাল
    def keep_drop(d):  # type: ignore[no-untyped-def]
        d["keys"]["http.url"]["class"] = "keep"

    expect("negative-2 (keep-ঘোষিত কিন্তু ড্রপ) ধরা পড়েনি", _mutated(keep_drop) == 1)

    # negative 3: drop-ঘোষিত key আসলে পাস করে (alpha.key → drop ভুল ঘোষণা) → লাল
    def drop_keep(d):  # type: ignore[no-untyped-def]
        d["keys"]["alpha.key"]["class"] = "drop"

    expect("negative-3 (drop-ঘোষিত কিন্তু পাস) ধরা পড়েনি", _mutated(drop_keep) == 1)

    # negative 4: genai SSOT drift (allowlist থেকে একটি মুছে ফেলা) → লাল
    def drift(d):  # type: ignore[no-untyped-def]
        d["genai_allowlist"] = []

    expect("negative-4 (genai drift) ধরা পড়েনি", _mutated(drift) == 1)

    if failures:
        print(f"telemetry_attr_guard self-test: {len(failures)} failure(s)", file=sys.stderr)
        for f in failures:
            print(f"  ✗ {f}", file=sys.stderr)
        return 1
    print("telemetry_attr_guard self-test: OK — positive সবুজ; অঘোষিত key / keep-drift / drop-drift / genai drift সব লাল প্রমাণিত")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = __import__("argparse").ArgumentParser(description="span-attribute census guard (issue #1012 AC5)")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="production tree census + wiring (CI)")
    group.add_argument("--self-test", action="store_true", help="hermetic নিশ্চিত-নেতিমক প্রমাণ")
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    return run_check(REPO_ROOT)


if __name__ == "__main__":
    sys.exit(main())

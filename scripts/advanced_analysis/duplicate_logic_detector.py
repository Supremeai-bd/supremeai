#!/usr/bin/env python3
"""
SupremeAI Duplicate Logic Detector — অনুরূপ কোড সনাক্তকরণ
==================================================
AST-ভিত্তিক স্ট্রাকচারাল তুলনা ব্যবহার করে ডুপ্লিকেট ফাংশন ও ক্লাস খুঁজে বের করে।
শুধুমাত্র স্ট্যান্ডার্ড লাইব্রেরি ব্যবহার করে।

বেরিয়া কোড: ০ = পরিষ্কার, ১ = ডুপ্লিকেট পাওয়া গেছে, ২ = ত্রুটি
"""

import argparse
import ast
import copy
import hashlib
import io
import math
import json
import os
import sys
import textwrap
import tokenize
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

# বাংলা (#1102): advisory join-এর operational default; CLI-তে override করা যায়, runtime guarantee নয়।
DEFAULT_MAX_POSTING_HITS = 2_000_000

# ── বাদ দেওয়ার পথ প্যাটার্ন ──────────────────────────────────────────────
EXCLUDED_DIRS = {
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".env",
    "node_modules",
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache", "archive", "_archive", "dist", "build", "coverage",
    ".cache", ".arena", ".local", ".next", ".venv_ci", "public-mirror",
}

EXCLUDED_SUFFIXES = {"_test.py", "_tests.py", "test_.py", "tests.py"}

# ── কেন্দ্রীয় প্যাকেজের অগ্রাধিকার ক্রম (বেশি কেন্দ্রীয় = বেশি অগ্রাধিকার) ───
CENTRALITY_RANK = {
    "core": 10,
    "models": 9,
    "services": 8,
    "utils": 7,
    "common": 6,
    "shared": 5,
    "lib": 4,
    "helpers": 3,
    "api": 2,
    "routers": 1,
}


class FuncInfo:
    """একটি ফাংশন/মেথডের বিশ্লেষণাত্মক তথ্য ধারণ করে।"""

    __slots__ = (
        "body_line_count",
        "body_lines",
        "class_name",
        "docstring_length",
        "end_line",
        "file",
        "has_docstring",
        "is_method",
        "interface_hash",
        "line",
        "name",
        "normalized_source",
        "param_count",
        "param_names",
        "qname",
        "structural_hash",
    )

    def __init__(
        self,
        file: str,
        line: int,
        end_line: int,
        name: str,
        param_count: int,
        param_names: list[str],
        body_line_count: int,
        structural_hash: str,
        normalized_source: str,
        body_lines: list[str],
        has_docstring: bool,
        docstring_length: int,
        is_method: bool = False,
        class_name: str | None = None,
        interface_hash: str | None = None,
    ):
        self.file = file
        self.line = line
        self.end_line = end_line
        self.name = name
        self.param_count = param_count
        self.param_names = param_names
        self.body_line_count = body_line_count
        self.structural_hash = structural_hash
        self.normalized_source = normalized_source
        self.body_lines = body_lines
        self.has_docstring = has_docstring
        self.docstring_length = docstring_length
        self.is_method = is_method
        self.class_name = class_name
        self.interface_hash = interface_hash
        self.qname = f"{class_name}.{name}" if class_name else name

    def centrality_score(self) -> float:
        """ফাইলের প্যাকেজ কেন্দ্রীয়তার স্কোর বের করে।"""
        parts = Path(self.file).parts
        score = 0.0
        for part in parts:
            if part in CENTRALITY_RANK:
                score += CENTRALITY_RANK[part]
        # গভীরে থাকা ফাইল কম কেন্দ্রীয়
        score -= len(parts) * 0.5
        return score

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "line": self.line,
            "end_line": self.end_line,
            "name": self.name,
            "qname": self.qname,
            "param_count": self.param_count,
            "param_names": self.param_names,
            "body_line_count": self.body_line_count,
            "structural_hash": self.structural_hash,
            "has_docstring": self.has_docstring,
            "docstring_length": self.docstring_length,
            "is_method": self.is_method,
            "class_name": self.class_name,
            "centrality": self.centrality_score(),
        }


class ClassInfo:
    """একটি ক্লাসের কাঠামোগত তথ্য ধারণ করে।"""

    __slots__ = (
        "base_classes",
        "file",
        "line",
        "method_count",
        "method_names",
        "name",
    )

    def __init__(
        self,
        file: str,
        line: int,
        name: str,
        method_names: list[str],
        base_classes: list[str],
    ):
        self.file = file
        self.line = line
        self.name = name
        self.method_names = sorted(method_names)
        self.method_count = len(method_names)
        self.base_classes = base_classes

    def structure_signature(self) -> str:
        """ক্লাস কাঠামোর একটি হ্যাশযোগ্য স্বাক্ষর তৈরি করে।"""
        sig = "|".join(self.method_names) + "||" + ",".join(self.base_classes)
        return hashlib.sha256(sig.encode()).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "line": self.line,
            "name": self.name,
            "method_names": self.method_names,
            "method_count": self.method_count,
            "base_classes": self.base_classes,
            "structure_sig": self.structure_signature(),
        }


class ASTNormalizer(ast.NodeTransformer):
    """বাংলা: local binding alpha-rename; API/literal/security boundary অক্ষত।"""

    def __init__(self):
        self.names: dict[str, str] = {}

    def visit_Name(self, node):
        node.id = self.names.get(node.id, node.id)
        return node

    def visit_FunctionDef(self, node):
        self.names = {}
        original_name = node.name
        node.name = "@function"
        if ast.get_docstring(node, clean=False) is not None:
            node.body = node.body[1:]
        # বাংলা: nested lexical scopes-এর binding অনুমান নয়; conservative exact-only।
        nested = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                  ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
        if any(isinstance(child, nested) for stmt in node.body for child in ast.walk(stmt)):
            return node
        args = node.args
        params = [*args.posonlyargs, *args.args, *args.kwonlyargs]
        if args.vararg:
            params.append(args.vararg)
        if args.kwarg:
            params.append(args.kwarg)
        external = {name for child in ast.walk(node)
                    if isinstance(child, (ast.Global, ast.Nonlocal)) for name in child.names}
        bound = [arg.arg for arg in params]
        bound.extend(child.id for child in ast.walk(node)
                     if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store))
        # বাংলা: invalid-identifier namespace বাস্তব global/local নামের সঙ্গে collide করে না।
        for name in bound:
            if name not in external and name not in self.names:
                self.names[name] = f"@local{len(self.names)}"
        self.names.setdefault(original_name, "@function")
        for arg in params:
            arg.arg = self.names.get(arg.arg, arg.arg)
        # defaults/annotations/decorators outer scope-এ evaluated; সেগুলো rename নয়।
        node.body = [self.visit(stmt) for stmt in node.body]
        self.names = {}
        return node

    visit_AsyncFunctionDef = visit_FunctionDef


def normalize_ast(node: ast.AST, *, copy_node: bool = True) -> str:
    """বাংলা: default-এ input অক্ষত; copy_node=False কেবল extractor-এর owned tree-তে।"""
    normalized = ASTNormalizer().visit(copy.deepcopy(node) if copy_node else node)
    return ast.dump(normalized, annotate_fields=True, include_attributes=False)


def compute_structural_hash(source: str) -> str:
    """নরমালাইজড উৎস থেকে SHA-২৫৬ হ্যাশের প্রথম ১৬ অক্ষর রিটার্ন করে।"""
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def is_test_file(filepath: str) -> bool:
    """ফাইলটি কি টেস্ট ফাইল কিনা তা যাচাই করে।"""
    basename = os.path.basename(filepath)
    for suffix in EXCLUDED_SUFFIXES:
        if basename.endswith(suffix) or basename.startswith("test_"):
            return True
    # পথে "test" বা "tests" ডিরেক্টরি থাকলে
    parts = Path(filepath).parts
    for part in parts:
        if part in ("tests", "test"):
            return True
    return False


def should_skip_dir(dirpath: str) -> bool:
    """ডিরেক্টরিটি এড়িয়ে যাওয়া উচিত কিনা যাচাই।"""
    dirname = os.path.basename(dirpath)
    return dirname in EXCLUDED_DIRS


def extract_source_lines(source: str, start_line: int, end_line: int) -> list[str]:
    """নির্দিষ্ট লাইন পরিসরের উৎস কোড বের করে।"""
    lines = source.splitlines()
    # AST লাইন নম্বর ১-ভিত্তিক
    return lines[start_line - 1 : end_line]


def get_param_info(func_node: ast.FunctionDef) -> tuple[int, list[str]]:
    """ফাংশনের প্যারামিটার সংখ্যা ও নাম বের করে (self/cls বাদ দিয়ে)।"""
    params = []
    for arg in [*func_node.args.posonlyargs, *func_node.args.args, *func_node.args.kwonlyargs]:
        if arg.arg not in ("self", "cls"):
            params.append(arg.arg)
    # *args, **kwargs যোগ
    if func_node.args.vararg:
        params.append(f"*{func_node.args.vararg.arg}")
    if func_node.args.kwarg:
        params.append(f"**{func_node.args.kwarg.arg}")
    return len(params), params


def has_docstring(func_node: ast.FunctionDef) -> tuple[bool, int]:
    """ফাংশনে ডকস্ট্রিং আছে কিনা ও তার দৈর্ঘ্য যাচাই।"""
    if (
        func_node.body
        and isinstance(func_node.body[0], ast.Expr)
        and isinstance(func_node.body[0].value, ast.Constant)
        and isinstance(func_node.body[0].value.value, str)
    ):
        return True, len(func_node.body[0].value.value)
    return False, 0


def get_end_line(node: ast.AST, source_lines: list[str]) -> int:
    """একটি AST নোডের শেষ লাইন নম্বর বের করে।"""
    if hasattr(node, "end_lineno") and node.end_lineno is not None:
        return node.end_lineno
    # ফলব্যাক: চিলড্রেন থেকে সর্বোচ্চ লাইন খোঁজা
    max_line = node.lineno if hasattr(node, "lineno") else 0
    for child in ast.walk(node):
        if hasattr(child, "lineno") and child.lineno:
            max_line = max(max_line, child.lineno)
        if hasattr(child, "end_lineno") and child.end_lineno:
            max_line = max(max_line, child.end_lineno)
    return max_line


def extract_functions_from_file(
    filepath: str, min_lines: int = 1, *, errors: list | None = None, module_info: dict | None = None
) -> tuple[list[FuncInfo], list[ClassInfo]]:
    """
    একটি পাইথন ফাইল থেকে সকল ফাংশন ও ক্লাসের তথ্য বের করে।
    ফাংশন, অ্যাসিঙ্ক ফাংশন এবং ক্লাস মেথড সব অন্তর্ভুক্ত।
    """
    if min_lines < 1:
        raise ValueError("min_lines must be positive")
    try:
        with tokenize.open(filepath) as handle:
            source = handle.read()
        tree = ast.parse(source, filename=filepath)
    except (OSError, SyntaxError, UnicodeError, LookupError) as exc:
        if errors is not None:
            errors.append({"path": filepath, "kind": type(exc).__name__})
        return [], []
    if module_info is not None:
        module_info["normalized_hash"] = hashlib.sha256(ast.dump(tree).encode()).hexdigest()
        module_info["imports"] = sorted({
            name for child in ast.walk(tree)
            for name in ([alias.name for alias in child.names] if isinstance(child, ast.Import)
                         else [child.module or "."] if isinstance(child, ast.ImportFrom) else [])
        })
    source_lines = source.splitlines()
    funcs: list[FuncInfo] = []
    classes: list[ClassInfo] = []

    def process_function(node: ast.FunctionDef, class_name: str | None = None) -> None:
        """একটি ফাংশন/মেথড প্রক্রিয়া করে।"""
        # নরমালাইজের আগে মূল নাম সংরক্ষণ (নরমালাইজার AST মিউটেট করে)
        original_name = node.name
        param_count, param_names = get_param_info(node)
        doc, doc_len = has_docstring(node)
        end_ln = get_end_line(node, source_lines)
        body_lines = source_lines[node.lineno - 1:end_ln]
        body_line_count = end_ln - node.lineno + 1

        if body_line_count < min_lines:
            return
        # বাংলা (#1102): normalization AST বদলায়; raw declaration-এর hash আগে নিই, source প্রকাশ নয়।
        declaration = [node.name, isinstance(node, ast.AsyncFunctionDef), class_name is not None,
                       ast.dump(node.args), ast.dump(node.returns) if node.returns else None,
                       [ast.dump(item) for item in node.decorator_list],
                       [ast.dump(item) for item in getattr(node, "type_params", [])]]
        interface_hash = hashlib.sha256(json.dumps(declaration).encode()).hexdigest()
        normalized = normalize_ast(node, copy_node=False)
        struct_hash = compute_structural_hash(normalized)

        is_method = class_name is not None
        info = FuncInfo(
            file=filepath,
            line=node.lineno,
            end_line=end_ln,
            name=original_name,
            param_count=param_count,
            param_names=param_names,
            body_line_count=body_line_count,
            structural_hash=struct_hash,
            normalized_source=normalized,
            body_lines=body_lines,
            has_docstring=doc,
            docstring_length=doc_len,
            is_method=is_method,
            class_name=class_name,
            interface_hash=interface_hash,
        )
        funcs.append(info)

    def process_class(node: ast.ClassDef) -> None:
        """একটি ক্লাস ও তার মেথড প্রক্রিয়া করে।"""
        method_names = []
        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # ডান্ডার মেথড বাদ (বেশিরভাগ ক্ষেত্রে বোকা তুলনা এড়াতে)
                if not item.name.startswith("__"):
                    method_names.append(item.name)
                process_function(item, class_name=node.name)

        base_names = []
        for base in node.bases:
            if isinstance(base, ast.Name):
                base_names.append(base.id)
            elif isinstance(base, ast.Attribute):
                base_names.append(base.attr)

        classes.append(
            ClassInfo(
                file=filepath,
                line=node.lineno,
                name=node.name,
                method_names=method_names,
                base_classes=base_names,
            )
        )

    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            process_function(node)
        elif isinstance(node, ast.ClassDef):
            process_class(node)

    return funcs, classes


def collect_all_py_files(root: str) -> list[str]:
    """রুট ডিরেক্টরি থেকে সকল প্রাসঙ্গিক .py ফাইল সংগ্রহ করে।"""
    py_files = []
    for dirpath, dirnames, filenames in os.walk(root):
        # বাদ দেওয়ার ডিরেক্টরি ফিল্টার
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS
                            and not d.startswith(".venv") and not Path(dirpath, d).is_symlink())
        for fname in sorted(filenames):
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(dirpath, fname)
            if Path(fpath).is_symlink() or is_test_file(fpath):
                continue
            py_files.append(fpath)
    return py_files


# ══════════════════════════════════════════════════════════════════════════════
# ডুপ্লিকেট সনাক্তকরণের কৌশল
# ══════════════════════════════════════════════════════════════════════════════


def detect_exact_structural_hash(
    funcs: list[FuncInfo],
) -> list[list[FuncInfo]]:
    """
    কৌশল ১: সঠিক স্ট্রাকচারাল হ্যাশ ম্যাচ।
    একই AST কঙ্কাল (ভেরিয়েবলের নাম পরিবর্তিত হলেও একই যুক্তি)।
    """
    hash_groups: dict[str, list[FuncInfo]] = defaultdict(list)
    for f in funcs:
        hash_groups[f.structural_hash].append(f)
    # শুধু একাধিক সদস্যের গ্রুপ রিটার্ন
    return [group for group in hash_groups.values() if len(group) > 1]


def detect_similar_signature(
    funcs: list[FuncInfo], min_lines: int
) -> list[list[FuncInfo]]:
    """
    কৌশল ২: সদৃশ ফাংশন স্বাক্ষর।
    একই প্যারামিটারের নাম/ধরন + অনুরূপ বডি আকার।
    """
    # প্যারামিটার নামের একটি স্বাক্ষর তৈরি (ক্রম সংরক্ষণ করে)
    sig_groups: dict[str, list[FuncInfo]] = defaultdict(list)
    for f in funcs:
        if f.body_line_count < min_lines:
            continue
        # প্যারামিটারের স্বাক্ষর: ক্রমসজ্জিত নাম + গণনা
        param_key = f"{f.param_count}:{','.join(sorted(f.param_names))}"
        # বডির আকার গ্রুপিং (±৩০% টলারেন্স)
        size_bucket = max(1, f.body_line_count // 5)  # ৫ লাইনের বাকেট
        key = f"{param_key}|{size_bucket}"
        sig_groups[key].append(f)

    results = []
    for group in sig_groups.values():
        if len(group) < 2:
            continue
        # একই ফাইলের গ্রুপ বাদ দেওয়া
        files_seen = set()
        unique_group = []
        for f in group:
            if f.file not in files_seen:
                files_seen.add(f.file)
                unique_group.append(f)
        if len(unique_group) > 1:
            results.append(unique_group)
    return results


def detect_similar_class_structure(
    classes: list[ClassInfo],
) -> list[list[ClassInfo]]:
    """
    কৌশল ৩: সদৃশ ক্লাস কাঠামো।
    একই মেথড নাম ও অনুরূপ মেথড সংখ্যার ক্লাস।
    """
    sig_groups: dict[str, list[ClassInfo]] = defaultdict(list)
    for c in classes:
        if c.method_count < 2:  # অতি ছোট ক্লাস এড়ানো
            continue
        sig = c.structure_signature()
        sig_groups[sig].append(c)

    results = []
    for group in sig_groups.values():
        if len(group) < 2:
            continue
        # একই ফাইলের ক্লাস বাদ
        files_seen = set()
        unique_group = []
        for c in group:
            if c.file not in files_seen:
                files_seen.add(c.file)
                unique_group.append(c)
        if len(unique_group) > 1:
            results.append(unique_group)
    return results


def token_shingles(source: str, width: int = 3) -> Counter:
    """বাংলা: ordered token shingles-এর multiplicity; token-set order/frequency হারায় না।"""
    tokens = [t.string for t in tokenize.generate_tokens(io.StringIO(source).readline)
              if t.type not in (tokenize.ENDMARKER, tokenize.NEWLINE, tokenize.NL,
                                tokenize.INDENT, tokenize.DEDENT, tokenize.COMMENT)]
    # বাংলা: full digest-এ internable compact feature; raw source shingles index-এ নয়।
    return Counter(hashlib.sha256(repr(tokens[i:i + width]).encode()).digest()
                   for i in range(max(1, len(tokens) - width + 1)))


def shingle_similarity(a: Counter, b: Counter) -> float:
    smaller, larger = (a, b) if len(a) <= len(b) else (b, a)
    shared = sum(min(count, larger.get(token, 0)) for token, count in smaller.items())
    total = sum(a.values()) + sum(b.values()) - shared
    return shared / total if total else 0.0


def _similarity_state_digest(state: dict) -> str:
    """বাংলা: corruption checksum, authentication/attestation নয়; কোনো source snippet রাখি না।"""
    return hashlib.sha256(json.dumps(state, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def _load_similarity_checkpoint(checkpoint: dict, fingerprint: str, count: int, threshold: float):
    """বাংলা: নিজের versioned local state ছাড়া malformed/stale cursor গ্রহণ নয়।"""
    if not isinstance(checkpoint, dict):
        raise ValueError("invalid similarity checkpoint")
    state = dict(checkpoint)
    checksum = state.pop("checksum", None)
    try:
        valid = checksum == _similarity_state_digest(state)
    except (TypeError, ValueError):
        valid = False
    if (not valid or state.get("schema") != "similarity-join/1"
            or state.get("fingerprint") != fingerprint):
        raise ValueError("stale or corrupted similarity checkpoint")
    cursor, seen, pairs = state.get("cursor"), state.get("seen"), state.get("pairs")
    if (not isinstance(cursor, list) or len(cursor) != 3
            or any(type(n) is not int or n < 0 for n in cursor)
            or cursor[0] >= count or not isinstance(seen, list)
            or any(type(n) is not int or not 0 <= n < cursor[0] for n in seen)
            or seen != sorted(set(seen)) or not isinstance(pairs, list)):
        raise ValueError("invalid similarity checkpoint cursor")
    for pair in pairs:
        if (not isinstance(pair, list) or len(pair) != 3
                or any(type(n) is not int for n in pair[:2]) or not 0 <= pair[0] < pair[1] < count
                or type(pair[2]) not in (float, int) or not threshold <= pair[2] <= 1
                or not math.isfinite(pair[2])):
            raise ValueError("invalid similarity checkpoint pairs")
    if len({(a, b) for a, b, _ in pairs}) != len(pairs):
        raise ValueError("duplicate similarity checkpoint pairs")
    counters = [state.get(key) for key in ("pairs_compared", "posting_hits", "batches")]
    if (any(type(n) is not int or n < 0 for n in counters)
            or not counters[1] >= counters[0] >= len(pairs) or counters[2] < 1):
        raise ValueError("invalid similarity checkpoint counters")
    return cursor, set(seen), [tuple(pair) for pair in pairs], counters


def indexed_similarity_pairs(funcs: list[FuncInfo], threshold: float, *, max_pairs: int = 20000,
                             max_posting_hits: int = DEFAULT_MAX_POSTING_HITS,
                             changed: set[str] | None = None, resume: dict | None = None,
                             input_identity: str = "", basis: str = "body") -> tuple[list[tuple], dict]:
    """বাংলা: bounded batch join; local checkpoint-এ cumulative pairs, scores deletion authority নয়।"""
    if (not 0 < threshold <= 1 or type(max_pairs) is not int or max_pairs < 1
            or type(max_posting_hits) is not int or max_posting_hits < 1 or basis not in ("body", "interface")):
        raise ValueError("invalid threshold/pair/posting budget")
    # বাংলা: engine/source/scope বদলালে cursor stale; budget বদলানো নিরাপদ operational option।
    identity = hashlib.sha256(Path(__file__).read_bytes())
    identity.update(json.dumps([threshold, sorted(changed) if changed is not None else None,
                                input_identity, basis], sort_keys=True).encode())
    feature_ids, counters = {}, []
    for func in funcs:
        interface_hash = getattr(func, "interface_hash", None)
        identity.update(json.dumps([func.file, func.normalized_source, interface_hash]).encode())
        # বাংলা: exact declaration-কে এক feature ধরি; একই bounded/resumable join, semantic score নয়।
        features = (token_shingles(func.normalized_source) if basis == "body"
                    else Counter({interface_hash: 1}) if interface_hash else Counter())
        compact = Counter()
        for token, count in features.items():
            identifier = feature_ids.setdefault(token, len(feature_ids))
            compact[identifier] = count
        counters.append(compact)
    fingerprint = identity.hexdigest()
    cursor, resumed_seen, pairs, prior = [0, 0, 0], set(), [], [0, 0, 0]
    if resume is not None:
        cursor, resumed_seen, pairs, prior = _load_similarity_checkpoint(resume, fingerprint, len(funcs), threshold)
    lengths = [sum(counter.values()) for counter in counters]
    frequencies = Counter(token for counter in counters for token in counter)
    postings: dict[tuple, list[int]] = defaultdict(list)
    changed_postings: dict[tuple, list[int]] = defaultdict(list)
    stats = {"functions": len(funcs), "pairs_compared": prior[0], "budget_exhausted": False,
             "algorithm": "weighted-jaccard-prefix-join" if basis == "body" else "exact-declared-interface-prefix-join",
             "interface_functions_missing": sum(not getattr(f, "interface_hash", None) for f in funcs),
             "max_pairs": max_pairs, "posting_hits": prior[1],
             "max_posting_hits": max_posting_hits, "stop_reason": None, "functions_indexed": 0,
             "batch_pairs_compared": 0, "batch_posting_hits": 0, "batches": prior[2] + 1,
             "checkpoint": None, "input_fingerprint": fingerprint}

    def pause(reason, position, seen):
        # বাংলা: cursor পরের unprocessed posting; unfinished pair seen-এ হারিয়ে যাবে না।
        state = {"schema": "similarity-join/1", "fingerprint": fingerprint, "cursor": position,
                 "seen": sorted(seen), "pairs": [list(pair) for pair in pairs],
                 "pairs_compared": stats["pairs_compared"], "posting_hits": stats["posting_hits"],
                 "batches": stats["batches"]}
        state["checksum"] = _similarity_state_digest(state)
        stats.update(budget_exhausted=True, stop_reason=reason, checkpoint=state)
        return pairs, stats

    for i, counter in enumerate(counters):
        prefix_len = lengths[i] - math.ceil(math.nextafter(threshold * lengths[i], -math.inf)) + 1
        prefix = []
        for token in sorted(counter, key=lambda token: (frequencies[token], token)):
            remaining = prefix_len - len(prefix)
            prefix.extend((token, n) for n in range(min(counter[token], remaining)))
            if len(prefix) >= prefix_len:
                break
        is_changed = changed is not None and funcs[i].file in changed
        query = postings if changed is None or is_changed else changed_postings
        if resume is not None and i == cursor[0]:
            if (cursor[1] >= len(prefix)
                    or cursor[2] >= len(query.get(prefix[cursor[1]], ()))):
                raise ValueError("invalid similarity checkpoint posting position")
        seen = resumed_seen if resume is not None and i == cursor[0] else set()
        if i >= cursor[0]:
            for k, token in enumerate(prefix):
                if i == cursor[0] and k < cursor[1]:
                    continue
                bucket = query.get(token, ())
                start = cursor[2] if i == cursor[0] and k == cursor[1] else 0
                for offset in range(start, len(bucket)):
                    j = bucket[offset]
                    if stats["batch_posting_hits"] >= max_posting_hits:
                        return pause("posting_hit_budget", [i, k, offset], seen)
                    stats["posting_hits"] += 1
                    stats["batch_posting_hits"] += 1
                    if j in seen:
                        continue
                    if min(lengths[i], lengths[j]) / max(lengths[i], lengths[j]) < threshold:
                        seen.add(j)
                        continue
                    if stats["batch_pairs_compared"] >= max_pairs:
                        # বাংলা: pending pair-র posting পরে গণনা/score হবে; double-count বা lost edge নয়।
                        stats["posting_hits"] -= 1
                        stats["batch_posting_hits"] -= 1
                        return pause("pair_budget", [i, k, offset], seen)
                    seen.add(j)
                    stats["pairs_compared"] += 1
                    stats["batch_pairs_compared"] += 1
                    score = shingle_similarity(counters[i], counters[j])
                    if score >= threshold:
                        pairs.append((j, i, score))
        # বাংলা: resume-এ prefix index পুনর্গঠন লাগে; ওই startup cost query budget নয়, পুরোনো query replay-ও নয়।
        for token in prefix:
            postings[token].append(i)
            if is_changed:
                changed_postings[token].append(i)
        stats["functions_indexed"] += 1
    return pairs, stats


def detect_substring_body_similarity(
    funcs: list[FuncInfo], min_lines: int, threshold: float
) -> list[list[FuncInfo]]:
    """বাংলা: legacy API-ও একই indexed engine ব্যবহার করে; greedy group-drop নয়।"""
    candidates = [f for f in funcs if f.body_line_count >= min_lines]
    pairs, stats = indexed_similarity_pairs(candidates, threshold)
    if stats["budget_exhausted"]:
        raise RuntimeError("similarity budget exhausted; use canonical advisory report for coverage")
    return [[candidates[i], candidates[j]] for i, j, _ in pairs
            if candidates[i].structural_hash != candidates[j].structural_hash]


# ══════════════════════════════════════════════════════════════════════════════
# ক্যানোনিকাল নির্বাচন ও তীব্রতা নির্ধারণ
# ══════════════════════════════════════════════════════════════════════════════


def choose_canonical(group: list[FuncInfo]) -> FuncInfo:
    """
    একটি গ্রুপ থেকে ক্যানোনিকাল (রাখার উপযুক্ত) সদস্য বেছে নেয়।
    অগ্রাধিকার: বেশি কেন্দ্রীয় প্যাকেজ > ভালো ডকস্ট্রিং > দীর্ঘ নাম > প্রথম।
    """
    best = group[0]
    best_score = _canonical_score(best)

    for f in group[1:]:
        score = _canonical_score(f)
        if score > best_score:
            best = f
            best_score = score

    return best


def _canonical_score(f: FuncInfo) -> float:
    """ক্যানোনিকাল স্কোর গণনা: যত বেশি, তত রাখার উপযুক্ত।"""
    score = 0.0
    # কেন্দ্রীয়তা
    score += f.centrality_score() * 2.0
    # ডকস্ট্রিং
    if f.has_docstring:
        score += 5.0
        score += min(f.docstring_length / 20.0, 5.0)  # দীর্ঘ ডকস্ট্রিং বোনাস
    # নামের দৈর্ঘ্য (বর্ণনামূলক নাম ভালো)
    score += min(len(f.name) * 0.3, 3.0)
    # ফাংশন নামে আন্ডারস্কোর কম থাকলে পাবলিক API
    if not f.name.startswith("_"):
        score += 2.0
    return score


def severity_for_group(
    group: list[FuncInfo], strategy: str
) -> tuple[str, str]:
    """
    ডুপ্লিকেট গ্রুপের তীব্রতা নির্ধারণ করে।
    রিটার্ন: (ইমোজি, বাংলা বর্ণনা)
    """
    if strategy == "exact_hash":
        # ভিন্ন নাম থাকলে বেশি গুরুতর
        names = {f.name for f in group}
        if len(names) > 1:
            return (
                "🔴",
                "অভিন্ন normalized structure, ভিন্ন নাম — context review প্রয়োজন",
            )
        return (
            "🔴",
            "অভিন্ন স্ট্রাকচারাল হ্যাশ — behavior equivalence-এর প্রমাণ নয়",
        )
    elif strategy == "similar_signature":
        return (
            "🟡",
            "সদৃশ স্বাক্ষর ও আকার — সম্ভবত ইচ্ছাকৃত অনুকরণ",
        )
    elif strategy == "similar_class":
        return (
            "🟡",
            "সদৃশ ক্লাস কাঠামো — একই মেথড নাম ও সংখ্যা",
        )
    elif strategy == "substring":
        return (
            "🟢",
            "সামান্য বডি ওভারল্যাপ — সম্ভবত সাধারণ প্যাটার্ন",
        )
    return ("🟢", "অজানা সাদৃশ্য")


def choose_canonical_class(group: list[ClassInfo]) -> ClassInfo:
    """ক্লাস গ্রুপ থেকে ক্যানোনিকাল বেছে নেয়।"""
    best = group[0]
    best_score = 0.0
    for c in group:
        score = 0.0
        parts = Path(c.file).parts
        for part in parts:
            if part in CENTRALITY_RANK:
                score += CENTRALITY_RANK[part]
        score -= len(parts) * 0.5
        score += len(c.name) * 0.2  # দীর্ঘ নাম বর্ণনামূলক
        if score > best_score:
            best = c
            best_score = score
    return best


# ══════════════════════════════════════════════════════════════════════════════
# রিপোর্ট তৈরি
# ══════════════════════════════════════════════════════════════════════════════


def make_func_duplicate_report(
    group: list[FuncInfo], strategy: str
) -> dict[str, Any]:
    """ফাংশন ডুপ্লিকেট গ্রুপের রিপোর্ট তৈরি করে।"""
    canonical = choose_canonical(group)
    emoji, description = severity_for_group(group, strategy)

    duplicates = []
    for f in group:
        if f is canonical:
            continue
        duplicates.append({
            "file": f.file,
            "line": f.line,
            "name": f.name,
            "qname": f.qname,
            "params": f.param_count,
            "body_lines": f.body_line_count,
            "has_docstring": f.has_docstring,
        })

    return {
        "canonical_is_heuristic": True,
        "automatic_consolidation_allowed": False,
        "severity": emoji,
        "severity_label": description,
        "strategy": strategy,
        "canonical": {
            "file": canonical.file,
            "line": canonical.line,
            "name": canonical.name,
            "qname": canonical.qname,
            "params": canonical.param_count,
            "body_lines": canonical.body_line_count,
            "has_docstring": canonical.has_docstring,
            "keep_reason": _keep_reason(canonical, group),
        },
        "duplicates": duplicates,
        "total_duplicates": len(duplicates),
    }


def _keep_reason(canonical: FuncInfo, group: list[FuncInfo]) -> str:
    """কেন এটি ক্যানোনিকাল তার কারণ বাংলায়।"""
    reasons = []
    if canonical.centrality_score() > 0:
        reasons.append("কেন্দ্রীয় প্যাকেজে অবস্থিত")
    if canonical.has_docstring:
        others_with_doc = sum(1 for f in group if f.has_docstring)
        if others_with_doc <= 1:
            reasons.append("একমাত্র ডকস্ট্রিংযুক্ত")
        else:
            reasons.append("ডকস্ট্রিং বেশি")
    if len(canonical.name) >= 15:
        reasons.append("বর্ণনামূলক নাম")
    if not canonical.name.startswith("_"):
        others_public = sum(1 for f in group if not f.name.startswith("_"))
        if others_public == 1:
            reasons.append("পাবলিক API")
    if not reasons:
        reasons.append("প্রথম আবিষ্কৃত")
    return ", ".join(reasons)


def make_class_duplicate_report(group: list[ClassInfo]) -> dict[str, Any]:
    """ক্লাস ডুপ্লিকেট গ্রুপের রিপোর্ট তৈরি করে।"""
    canonical = choose_canonical_class(group)
    duplicates = []
    for c in group:
        if c is canonical:
            continue
        duplicates.append({
            "file": c.file,
            "line": c.line,
            "name": c.name,
            "method_count": c.method_count,
            "method_names": c.method_names,
            "bases": c.base_classes,
        })

    return {
        "canonical_is_heuristic": True,
        "automatic_consolidation_allowed": False,
        "severity": "🟡",
        "severity_label": "সদৃশ ক্লাস কাঠামো — একই মেথড নাম ও সংখ্যা",
        "strategy": "similar_class",
        "canonical": {
            "file": canonical.file,
            "line": canonical.line,
            "name": canonical.name,
            "method_count": canonical.method_count,
            "method_names": canonical.method_names,
            "bases": canonical.base_classes,
        },
        "duplicates": duplicates,
        "total_duplicates": len(duplicates),
    }


def _append_importer_line(
    lines: list[str],
    results: dict[str, Any],
    filepath: str,
    indent: int = 8,
) -> None:
    """importer_counts থাকলে একটি লাইন যোগ করে (prod/test/soft)।"""
    counts = results.get("importer_counts") or {}
    if not counts:
        return
    # পথ normalize করে খুঁজি (results-এর key গুলো py_files থেকে, যা abs path)
    norm = os.path.normpath(os.path.abspath(filepath))
    entry = counts.get(norm) or counts.get(filepath)
    if not entry:
        return
    pad = " " * indent
    prod = entry.get("prod", 0)
    test = entry.get("test", 0)
    soft = entry.get("soft", 0)
    if prod == 0 and test == 0:
        marker = "⚠️  0 static importer — runtime/entrypoint/soft reference যাচাই প্রয়োজন; deletion evidence নয়"
    elif prod == 0:
        marker = f"⚠️  0 prod / {test} test importer — test আপডেট দরকার"
    else:
        marker = f"📦 {prod} prod / {test} test importer"
    if soft:
        marker += f" (+{soft} soft ref)"
    lines.append(f"{pad}{marker}")


def format_text_report(results: dict[str, Any]) -> str:
    """মানব-পাঠযোগ্য টেক্সট রিপোর্ট তৈরি করে।"""
    lines = []
    lines.append("")
    lines.append("═" * 70)
    lines.append("  SupremeAI ডুপ্লিকেট লজিক সনাক্তকরণ প্রতিবেদন")
    lines.append("  Duplicate Logic Detection Report")
    lines.append("  canonical কেবল heuristic; context/consumer/regression evidence ছাড়া merge/delete নয়।")
    lines.append("═" * 70)
    lines.append("")

    total_groups = 0
    total_dupes = 0
    severity_counts = {"🔴": 0, "🟡": 0, "🟢": 0}

    # কৌশল অনুসারে গ্রুপ করা
    for strategy_label, strategy_key in [
        ("অভিন্ন স্ট্রাকচারাল হ্যাশ (Exact Structural Hash)", "exact_hash"),
        ("সদৃশ ফাংশন স্বাক্ষর (Similar Signature)", "similar_signature"),
        ("সদৃশ ক্লাস কাঠামো (Similar Class Structure)", "similar_class"),
        ("সাবস্ট্রিং বডি সাদৃশ্য (Substring Body Similarity)", "substring"),
    ]:
        groups = results.get(strategy_key, [])
        if not groups:
            continue

        lines.append(f"\n{'─' * 70}")
        lines.append(f"  {strategy_label}")
        lines.append(f"  গ্রুপ সংখ্যা: {len(groups)}")
        lines.append(f"{'─' * 70}")

        for idx, group_report in enumerate(groups, 1):
            emoji = group_report["severity"]
            desc = group_report["severity_label"]
            severity_counts[emoji] = severity_counts.get(emoji, 0) + 1

            total_groups += 1
            total_dupes += group_report["total_duplicates"]

            lines.append(f"\n  {emoji} গ্রুপ {idx}: {desc}")
            lines.append(f"     কৌশল: {strategy_key}")

            if "canonical" in group_report:
                can = group_report["canonical"]
                # রিলেটিভ পথ দেখানো
                rel_can = _relative_path(can["file"])
                # func-এ qname, class-এ name থাকে — উভয় সমর্থন
                can_name = can.get("qname") or can.get("name", "?")
                lines.append(f"     ✅ রাখার উপযুক্ত: {can_name} @ {rel_can}:{can['line']}")
                if "keep_reason" in can:
                    lines.append(f"        কারণ: {can['keep_reason']}")
                # func-এ params/body_lines/has_docstring আছে, class-এ নাও থাকতে পারে
                if "params" in can:
                    lines.append(
                        f"        প্যারামিটার: {can['params']}, "
                        f"লাইন: {can['body_lines']}, "
                        f"ডকস্ট্রিং: {'হ্যাঁ' if can['has_docstring'] else 'না'}"
                    )
                elif "method_count" in can:
                    lines.append(
                        f"        মেথড: {can['method_count']}, "
                        f"বেস: {', '.join(can.get('bases', [])) or 'none'}"
                    )
                _append_importer_line(lines, results, can["file"], indent=8)

            for dup in group_report.get("duplicates", []):
                rel_dup = _relative_path(dup["file"])
                dup_name = dup.get("qname") or dup.get("name", "?")
                lines.append(
                    f"     ⚠️  ডুপ্লিকেট: {dup_name} @ {rel_dup}:{dup['line']}"
                )
                if "params" in dup:
                    lines.append(
                        f"        প্যারামিটার: {dup['params']}, "
                        f"লাইন: {dup['body_lines']}, "
                        f"ডকস্ট্রিং: {'হ্যাঁ' if dup['has_docstring'] else 'না'}"
                    )
                elif "method_count" in dup:
                    lines.append(
                        f"        মেথড: {dup['method_count']}, "
                        f"বেস: {', '.join(dup.get('bases', [])) or 'none'}"
                    )
                _append_importer_line(lines, results, dup["file"], indent=8)

    # সারসংক্ষেপ
    lines.append(f"\n{'═' * 70}")
    lines.append("  সারসংক্ষেপ (Summary)")
    lines.append(f"{'═' * 70}")
    lines.append(f"  স্ক্যান করা ফাইল: {results.get('files_scanned', 0)}")
    lines.append(f"  বিশ্লেষিত ফাংশন: {results.get('functions_analyzed', 0)}")
    lines.append(f"  বিশ্লেষিত ক্লাস: {results.get('classes_analyzed', 0)}")
    lines.append(f"  মোট ডুপ্লিকেট গ্রুপ: {total_groups}")
    lines.append(f"  মোট ডুপ্লিকেট উদাহরণ: {total_dupes}")
    lines.append("")
    lines.append(f"  🔴 অভিন্ন যুক্তি (গুরুতর): {severity_counts.get('🔴', 0)}")
    lines.append(f"  🟡 সদৃশ কাঠামো (মাঝারি): {severity_counts.get('🟡', 0)}")
    lines.append(f"  🟢 সামান্য ওভারল্যাপ (হালকা): {severity_counts.get('🟢', 0)}")
    lines.append(f"{'═' * 70}")
    lines.append("")

    return "\n".join(lines)


def _relative_path(filepath: str) -> str:
    """রুট ডিরেক্টরি অনুযায়ী আপেক্ষিক পথ দেখায়।"""
    try:
        return str(Path(filepath).relative_to(REPO_ROOT))
    except ValueError:
        return filepath


# ══════════════════════════════════════════════════════════════════════════════
# মূল প্রবাহ
# ══════════════════════════════════════════════════════════════════════════════

def _detect_repo_root() -> str:
    """
    হার্ডকোডেড পথের বদলে স্বয়ংক্রিয়ভাবে repo root শনাক্ত করে।
    __file__ থেকে উপরে উঠে .git বা backend/ ডিরেক্টরি খোঁজে।
    """
    here = Path(__file__).resolve()
    cand = here
    for _ in range(6):
        cand = cand.parent
        if (cand / ".git").exists() or (cand / "backend").is_dir():
            return str(cand)
    return str(here.parent.parent.parent)


REPO_ROOT = _detect_repo_root()


# ── Importer Graph ইন্টিগ্রেশন ─────────────────────────────────────────────
# নির্ভুল AST-ভিত্তিক ইম্পোর্টার গণনা (আলাদা মডিউলে, একই ডিরেক্টরিতে)।
# ম্যানুয়াল grep-এর ৩০–৫০% ভুল গণনা এড়াতে এটি ব্যবহার করা হয়।
IMPORTER_GRAPH_AVAILABLE = False
_ig_mod = None  # type: ignore[assignment]
_ig_err_msg = ""
try:
    _ig_dir = str(Path(__file__).resolve().parent)
    if _ig_dir not in sys.path:
        sys.path.insert(0, _ig_dir)
    import importer_graph as _ig_mod  # type: ignore[no-redef]
    IMPORTER_GRAPH_AVAILABLE = True
except Exception as _ig_err:  # pragma: no cover
    _ig_err_msg = str(_ig_err)


def main() -> int:
    """
    মূল ফাংশন — সমস্ত বিশ্লেষণ ও রিপোর্টিং এখানে ঘটে।
    বেরিয়া কোড: ০=পরিষ্কার, ১=ডুপ্লিকেট পাওয়া, ২=ত্রুটি
    """
    parser = argparse.ArgumentParser(
        description="SupremeAI ডুপ্লিকেট লজিক সনাক্তকরণ (AST-ভিত্তিক)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""
        উদাহরণ:
          %(prog)s                              # ডিফল্ট: core/ স্ক্যান
          %(prog)s --json                       # JSON আউটপুট
          %(prog)s --min-lines 10               # ১০+ লাইনের ফাংশন শুধু
          %(prog)s --threshold 0.9              # ৯০%% ওভারল্যাপ প্রয়োজন
          %(prog)s --path backend/brain/        # নির্দিষ্ট পথ স্ক্যান
        """),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="JSON ফরম্যাটে আউটপুট দেখাও",
    )
    parser.add_argument(
        "--min-lines",
        type=int,
        default=5,
        help="ন্যূনতম ফাংশন বডি লাইন (ডিফল্ট: ৫)",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.8,
        help="সাদৃশ্য থ্রেশহোল্ড ০-১ (ডিফল্ট: ০.৮)",
    )
    parser.add_argument(
        "--path",
        type=str,
        default=os.path.join(REPO_ROOT, "core"),
        help="স্ক্যান করার রুট পথ (ডিফল্ট: core/)",
    )
    parser.add_argument(
        "--importer-audit",
        type=str,
        default=None,
        help="একটি ফাইলের নিখুঁত ইম্পোর্টার তালিকা দেখাও (AST-ভিত্তিক, নির্ভুল)",
    )
    parser.add_argument(
        "--orphans",
        action="store_true",
        help="0-production-importer ফাইল তালিকা (মুছার প্রার্থী, AST-ভিত্তিক)",
    )
    parser.add_argument(
        "--include-test-importers",
        action="store_true",
        default=False,
        help="orphans মোডে test ইম্পোর্টারও গণনা করো (ডিফল্ট: production শুধু)",
    )
    parser.add_argument(
        "--with-importers",
        action="store_true",
        default=False,
        help="ডুপ্লিকেট রিপোর্টে প্রতিটি সদস্যের importer count যোগ করো",
    )

    args = parser.parse_args()

    # ── Importer Graph মোড (--importer-audit / --orphans) ─────────────
    if args.importer_audit or args.orphans:
        if not IMPORTER_GRAPH_AVAILABLE:
            print(
                f"❌ Importer Graph ইঞ্জিন লোড করা যায়নি: {_ig_err_msg}",
                file=sys.stderr,
            )
            return 2
        roots = [args.path]
        graph = _ig_mod.build_graph(roots, include_tests=True)  # type: ignore[union-attr]
        _ig_mod.scan_patch_strings(graph)  # type: ignore[union-attr]
        _ig_mod.scan_module_string_constants(graph)  # type: ignore[union-attr]
        if args.importer_audit:
            print(_ig_mod.format_audit_report(graph, args.importer_audit))  # type: ignore[union-attr]
            return 0
        print(
            _ig_mod.format_orphans_report(  # type: ignore[union-attr]
                graph, prod_only=not args.include_test_importers
            )
        )
        return 0

    scan_root = args.path
    min_lines = args.min_lines
    threshold = args.threshold
    if min_lines < 1 or not 0 < threshold <= 1:
        print("Invalid min-lines/threshold", file=sys.stderr)
        return 2

    # ── ধাপ ১: ফাইল সংগ্রহ ──────────────────────────────────────────
    if not os.path.isdir(scan_root):
        print(f"❌ ত্রুটি: পাথ বিদ্যমান নেই — {scan_root}", file=sys.stderr)
        return 2

    print(f"🔍 স্ক্যান চলছে: {scan_root}", file=sys.stderr)
    print(f"   ন্যূনতম লাইন: {min_lines}, থ্রেশহোল্ড: {threshold}", file=sys.stderr)

    py_files = collect_all_py_files(scan_root)
    print(f"   পাওয়া .py ফাইল: {len(py_files)}", file=sys.stderr)

    # ── ধাপ ২: ফাংশন ও ক্লাস বের করা ────────────────────────────────
    all_funcs: list[FuncInfo] = []
    all_classes: list[ClassInfo] = []
    diagnostics = []
    parse_errors = 0

    for i, fpath in enumerate(py_files, 1):
        if i % 200 == 0:
            print(f"   প্রক্রিয়াকরণ: {i}/{len(py_files)}...", file=sys.stderr)
        try:
            funcs, classes = extract_functions_from_file(fpath, min_lines=min_lines, errors=diagnostics)
            all_funcs.extend(funcs)
            all_classes.extend(classes)
        except Exception:
            parse_errors += 1

    parse_errors += len(diagnostics)

    # ন্যূনতম লাইন ফিল্টার (কিছু কৌশলে প্রযোজ্য)
    funcs_for_hash = all_funcs  # বাংলা: extraction-এই সব strategy-র min-lines প্রযোজ্য
    funcs_for_sig = [f for f in all_funcs if f.body_line_count >= min_lines]

    print(f"   বিশ্লেষিত ফাংশন: {len(all_funcs)}, ক্লাস: {len(all_classes)}", file=sys.stderr)
    if parse_errors:
        print(f"   ⚠ পার্স ত্রুটি: {parse_errors} ফাইল", file=sys.stderr)

    # ── ধাপ ৩: ডুপ্লিকেট সনাক্তকরণ (চারটি কৌশল) ───────────────────
    print("   কৌশল ১: স্ট্রাকচারাল হ্যাশ ম্যাচ...", file=sys.stderr)
    exact_hash_groups = detect_exact_structural_hash(funcs_for_hash)

    print("   কৌশল ২: সদৃশ স্বাক্ষর...", file=sys.stderr)
    similar_sig_groups = detect_similar_signature(funcs_for_sig, min_lines)

    print("   কৌশল ৩: সদৃশ ক্লাস কাঠামো...", file=sys.stderr)
    similar_class_groups = detect_similar_class_structure(all_classes)

    print("   কৌশল ৪: সাবস্ট্রিং বডি সাদৃশ্য...", file=sys.stderr)
    pairs, similarity_stats = indexed_similarity_pairs(funcs_for_sig, threshold)
    substring_groups = [[funcs_for_sig[i], funcs_for_sig[j]] for i, j, _ in pairs
                        if funcs_for_sig[i].structural_hash != funcs_for_sig[j].structural_hash]

    # ── ধাপ ৪: রিপোর্ট তৈরি ────────────────────────────────────────
    # সব ডুপ্লিকেটের মোট সংখ্যা
    total_duplicate_count = (
        len(exact_hash_groups)
        + len(similar_sig_groups)
        + len(similar_class_groups)
        + len(substring_groups)
    )

    # ── ঐচ্ছিক: Importer Graph দিয়ে প্রতিটি ডুপ্লিকেট সদস্যের importer count ──
    importer_counts: dict[str, dict[str, int]] = {}
    if args.with_importers and IMPORTER_GRAPH_AVAILABLE:
        print("   কৌশল ৫: Importer Graph নির্মাণ (নির্ভুল গণনা)...", file=sys.stderr)
        ig_graph = _ig_mod.build_graph([scan_root], include_tests=True)  # type: ignore[union-attr]
        _ig_mod.scan_patch_strings(ig_graph)  # type: ignore[union-attr]
        _ig_mod.scan_module_string_constants(ig_graph)  # type: ignore[union-attr]
        for fpath in py_files:
            edges = ig_graph.reverse.get(fpath, [])
            prod = test = soft = 0
            seen_prod: set[str] = set()
            seen_test: set[str] = set()
            for e in edges:
                if e.importer == fpath:
                    continue
                if e.importer in ig_graph.test_files:
                    if e.importer not in seen_test:
                        seen_test.add(e.importer)
                        test += 1
                else:
                    if e.importer not in seen_prod:
                        seen_prod.add(e.importer)
                        prod += 1
            soft = len(ig_graph.soft_refs.get(fpath, []))
            importer_counts[fpath] = {"prod": prod, "test": test, "soft": soft}

    results = {
        "advisory_only": True,
        "automatic_consolidation_allowed": False,
        "scan_status": "PARTIAL" if parse_errors or similarity_stats["budget_exhausted"] else "COMPLETE",
        "similarity_index": similarity_stats,
        "files_scanned": len(py_files),
        "functions_analyzed": len(all_funcs),
        "classes_analyzed": len(all_classes),
        "parse_errors": parse_errors,
        "importer_graph_available": IMPORTER_GRAPH_AVAILABLE,
        "importer_counts": importer_counts,
        "exact_hash": [
            make_func_duplicate_report(g, "exact_hash") for g in exact_hash_groups
        ],
        "similar_signature": [
            make_func_duplicate_report(g, "similar_signature")
            for g in similar_sig_groups
        ],
        "similar_class": [
            make_class_duplicate_report(g) for g in similar_class_groups
        ],
        "substring": [
            make_func_duplicate_report(g, "substring") for g in substring_groups
        ],
        "total_groups": total_duplicate_count,
    }

    # ── ধাপ ৫: আউটপুট ───────────────────────────────────────────────
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        report = format_text_report(results)
        print(report)

    print(
        f"✅ সম্পন্ন: {total_duplicate_count} ডুপ্লিকেট গ্রুপ পাওয়া",
        file=sys.stderr,
    )

    # বেরিয়া কোড
    if parse_errors > 0 or similarity_stats["budget_exhausted"]:
        return 2
    if total_duplicate_count > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

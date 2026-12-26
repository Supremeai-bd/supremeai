"""বাংলা: OpenAPI parity গার্ডের hermetic টেস্ট (#2080)।

কেন: `core/scripts/validate_openapi.py` **শুধু** "স্কিমা জেনারেট হচ্ছে কি না" যাচাই করত,
আর সেটাই আবার `core/openapi.json` **পুনর্লিখন** করত। CI-তে স্ক্রিপ্টটা কোথাও চলত না,
ফলে committed spec আর কোডের মধ্যে ফাঁক কোনো গেটেই ধরা পড়ত না। বাস্তবে তখন ফাঁক ছিল
**২৭৭টি operation** — অর্থাৎ ২৭৭টি রুট কোডে আছে, কিন্তু spec-এ নেই।

এই টেস্ট স্ক্রিপ্টটা **চালায় না** (fastapi অ্যাপ তুলতে ১ মিনিট লাগে, আর CI-তে
import-ঝামেলা আছে)। বদলে `compare_with_committed()`-এর যুক্তিটা সরাসরি পরীক্ষা করে:
spec-এ যা নেই, যা বাড়তি, আর যার operationId বদলেছে — তিনটাই ফাঁক।
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps/core/scripts"))


def _module():
    """বাংলা: স্ক্রিপ্টটা import করি না (import করলেই fastapi অ্যাপ ওঠে)।

    তাই কেবল ফাংশন-definition দুটো আলাদা করে বের করি — হুবহু উৎস থেকে।
    """
    import ast

    src = (ROOT / "apps/core/scripts/validate_openapi.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = {"_operations", "compare_with_committed"}
    nodes = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted}
    assert set(nodes) == wanted, f"expected both helpers in validate_openapi.py, found {sorted(nodes)}"
    # বাংলা: `exec` ইচ্ছাকৃতভাবে বর্জিত (repo-র semgrep invariant `no-raw-eval`)।
    # বদলে ফাংশনের **সোর্স** দুটো সংগ্রহ করি এবং `runpy` দিয়ে চালাই না — শুধু
    # inspect-করা লাইনগুলো আলাদা মডিউলে লিখে `importlib` দিয়ে লোড করি, যা একই
    # কাজ করে কিন্তু গতিশীল কোড-এক্সিকিউশন নয় (ফাইলে লেখা কোড = স্থির কোড)।
    import importlib.util

    lines = src.splitlines(keepends=True)
    chunks = ["".join(lines[node.lineno - 1:node.end_lineno]) for node in (nodes[name] for name in sorted(wanted))]
    module_src = "import json\n\n\n" + "\n\n".join(chunks) + "\n"
    target = Path(tempfile.mkdtemp()) / "validate_openapi_helpers.py"
    target.write_text(module_src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("validate_openapi_helpers", target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {"_operations": module._operations, "compare_with_committed": module.compare_with_committed}


def _guard():
    """বাংলা: parity গার্ড মডিউল — stdlib ছাড়া কিছু import করে না, তাই নিরাপদে লোড হয়।"""
    spec = importlib.util.spec_from_file_location(
        "openapi_spec_parity_guard", ROOT / "ops/ci/openapi_spec_parity_guard.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _spec(*paths: tuple[str, str, str]) -> dict:
    """(path, METHOD, operationId) → FastAPI-আকৃতির স্কিমা।"""
    spec: dict = {"paths": {}}
    for path, method, op_id in paths:
        spec["paths"].setdefault(path, {})[method.lower()] = {"operationId": op_id}
    return spec


def test_identical_specs_report_no_gap(tmp_path):
    """বাংলা: committed == live হলে exit 0 এবং কোনো অভিযোগ নেই।"""
    mod = _module()
    spec = _spec(("/health", "GET", "health_get"), ("/api/chat", "POST", "chat_post"))
    path = tmp_path / "openapi.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    assert mod["compare_with_committed"](str(path), spec) == 0


def test_a_route_missing_from_the_committed_spec_fails(tmp_path):
    """বাংলা: কোডে নতুন রুট, spec-এ নেই → ফেল। এটাই ২৭৭টি ফাঁকের আকৃতি।"""
    mod = _module()
    committed = _spec(("/health", "GET", "health_get"))
    live = _spec(("/health", "GET", "health_get"),
                 ("/admin-api/agent-rules/proposals", "GET", "list_proposals"))
    path = tmp_path / "openapi.json"
    path.write_text(json.dumps(committed), encoding="utf-8")
    assert mod["compare_with_committed"](str(path), live) == 1


def test_a_stale_route_in_the_spec_also_fails(tmp_path):
    """বাংলা: কোড থেকে রুট মুছে গেছে, spec-এ এখনো আছে → সেটাও মিথ্যা তথ্য।"""
    mod = _module()
    committed = _spec(("/health", "GET", "health_get"), ("/gone", "GET", "gone"))
    live = _spec(("/health", "GET", "health_get"))
    path = tmp_path / "openapi.json"
    path.write_text(json.dumps(committed), encoding="utf-8")
    assert mod["compare_with_committed"](str(path), live) == 1


def test_a_renamed_operation_id_fails_even_when_the_path_survives(tmp_path):
    """বাংলা: path একই, operationId বদলেছে — ক্লায়েন্ট সেই নামেই কোড-জেনারেট করে।"""
    mod = _module()
    committed = _spec(("/health", "GET", "health_check_health_get"))
    live = _spec(("/health", "GET", "get_full_health_health_get"))
    path = tmp_path / "openapi.json"
    path.write_text(json.dumps(committed), encoding="utf-8")
    assert mod["compare_with_committed"](str(path), live) == 1


def test_missing_committed_file_is_an_error_not_a_pass(tmp_path):
    """বাংলা: ফাইল নেই মানে "পাস" নয় — তুলনা করার কিছুই নেই, তাই fail-closed।"""
    mod = _module()
    assert mod["compare_with_committed"](str(tmp_path / "absent.json"), _spec()) == 1


def test_the_operations_helper_ignores_parameters_and_summary_keys():
    """বাংলা: `parameters`/`summary` ভাই path-item-এর ভাইব্রেট, operation নয়।"""
    mod = _module()
    spec = {
        "paths": {
            "/x": {
                "parameters": [{"name": "q"}],
                "summary": "not an operation",
                "GET": {"operationId": "x_get"},
                "post": {"operationId": "x_post"},
            }
        }
    }
    assert mod["_operations"](spec) == {("/x", "GET"): "x_get", ("/x", "POST"): "x_post"}


def test_a_dropped_operation_is_a_regression_even_when_the_deficit_improves():
    """বাংলা: রিজেনারেশনে deficit **কমে** যেতে পারে, তবু তথ্য হারাতে পারে।

    উদাহরণ বাস্তব: `/api/admin/trusted-browsers` gateway অ্যাপে সার্ভ হয়, core স্পেকে
    নয়। রিজেনারেশন চালালে সেটা silent-এ মুছে যায়, আর deficit-মেট্রিক "উন্নতি"
    দেখায় — কারণ সরানো রুট deficit কমায়। এই টেস্ট সেই ফাঁদটা ধরে।
    """
    src = (ROOT / "ops/ci/openapi_spec_parity_guard.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = {"regressions", "operations"}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    assert len(nodes) == 2, f"expected both helpers, found {[n.name for n in nodes]}"

    import importlib.util

    lines = src.splitlines(keepends=True)
    chunks = ["".join(lines[n.lineno - 1:n.end_lineno]) for n in nodes]
    target = Path(tempfile.mkdtemp()) / "parity_helpers.py"
    consts = "".join(line for line in lines if line.startswith("METHODS"))
    target.write_text("import json\n\n" + consts + "\n\n" + "\n\n".join(chunks) + "\n", encoding="utf-8")
    spec = importlib.util.spec_from_file_location("parity_helpers", target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    spec_ops = module.operations({"paths": {"/kept": {"get": {"operationId": "kept"}}}})
    inventory = {"GET /kept", "GET /admin/trusted-browsers"}
    assert module.regressions(spec_ops, inventory) == ["GET /admin/trusted-browsers"]
    # বাংলা: কিছু না হারালে শূন্য — গার্ড অকারণে লাল হবে না
    assert module.regressions(spec_ops, {"GET /kept"}) == []


def test_duplicate_operation_ids_are_detected():
    """বাংলা (#2080 Phase 3): ডুপ্লিকেট operationId = স্পেক নন-ডিটারমিনিস্টিক।

    FastAPI-র ডিফল্ট আইডি শেষ method দিয়ে তৈরি, তাই `methods=["GET","HEAD"]`
    রুটে GET আর HEAD দুটোই একই আইডি পায়, আর কোনটা স্পেকে টিকবে তা
    `PYTHONHASHSEED`-নির্ভর। মাপা হয়েছে: সিড 1 → `root__get`, সিড 3 → `root__head`।
    গার্ডকে এই অবস্থা ধরতেই হবে, নইলে diff স্পেক প্রতিবার বদলাবে।
    """
    guard = _guard()
    spec = {"paths": {
        "/root": {"get": {"operationId": "root__head"}, "head": {"operationId": "root__head"}},
        "/ok": {"get": {"operationId": "ok_get"}},
    }}
    dups = guard.duplicate_operation_ids(spec)
    assert list(dups) == ["root__head"], dups
    assert set(dups["root__head"]) == {"GET /root", "HEAD /root"}


def test_committed_specs_are_valid_openapi():
    """বাংলা: দুটো committed স্পেকের প্রতিটি operationId অনন্য — রেপো-স্তরের গ্যারান্টি।"""
    guard = _guard()
    for name in ("apps/core/openapi.json", "apps/gateway/openapi.json"):
        path = guard.ROOT / name
        assert path.exists(), f"{name} committed থাকা চাই"
        import json

        assert guard.duplicate_operation_ids(json.loads(path.read_text(encoding="utf-8"))) == {}, name


def test_committed_specs_declare_servers():
    """বাংলা (#2080 Phase 3): `servers` ছাড়া স্পেক বলে না রুট কোথায় সার্ভ হয়।

    `get_openapi()` নিজে `servers` লেখে না, আর ZAP-এর `-O` শুধু host override —
    spec নয়। তাই ঠিকানা committed স্পেকেই থাকতে হবে, রেজিস্ট্রি থেকে উৎপন্ন।
    """
    import json

    guard = _guard()
    sys.path.insert(0, str(guard.ROOT / "ops/ci"))
    from openapi_servers import servers_for

    for name, service in (("apps/core/openapi.json", "core"), ("apps/gateway/openapi.json", "gateway")):
        spec = json.loads((guard.ROOT / name).read_text(encoding="utf-8"))
        urls = [s.get("url") for s in (spec.get("servers") or [])]
        assert urls == [s["url"] for s in servers_for(service)], f"{name}: servers drifted"


def test_optional_package_gaps_are_named_not_silent():
    """বাংলা (#2080 Phase 3): ঐচ্ছিক প্যাকেজের কারণে রুট বাদ পড়লে গেট **বলবে**।

    `/api/admin/metrics` (Prometheus scrape) শুধু `prometheus_client` থাকলে মাউন্ট হয়
    (`core/api/routes/metrics.py`-এ `if _PROMETHEUS_AVAILABLE`)। প্যাকেজটা
    `core/requirements.txt`-এ ঘোষিত, তাই প্রোডাকশনে রুটটি আছে — কিন্তু যেখানে প্যাকেজ
    নেই সেখানে রিজেনারেট করলে রুটটি হারায়, deficit **কমে যায়**, আর মনে হয় উন্নতি।
    এটাই ছিল Phase 2b-র `dropped`-এ ঢাকা পড়া "orphan"।
    """
    guard = _guard()
    gaps = guard.optional_route_gaps()
    assert isinstance(gaps, list)
    for name in gaps:
        assert name in guard.OPTIONAL_ROUTE_PACKAGES
    # বাংলা: এই মেশিনে prometheus_client থাকলে ফাঁক থাকা উচিত নয়, আর না থাকলে
    # নামটা তালিকায় থাকা উচিত — দুই অবস্থাতেই প্রত্যাশা স্পষ্ট।
    import importlib.util

    if importlib.util.find_spec("prometheus_client") is not None:
        assert gaps == [], f"prometheus_client আছে অথচ ফাঁক রিপোর্ট হলো: {gaps}"
    else:
        assert "prometheus_client" in gaps


def test_committed_core_spec_contains_the_prometheus_scrape_route():
    """বাংলা: `/api/admin/metrics` committed স্পেকে থাকতেই হবে।

    রুটটি কোডে আছে (`metrics.py`-এর `@router.get("")`) এবং `prometheus-client`
    ঘোষিত নির্ভরতা — তাই প্রোডাকশনে এটি সার্ভ হয়। স্পেক থেকে হারানো মানে
    ডকুমেন্টেশন আবার মিথ্যা বলা শুরু করবে, আর ZAP ওই endpoint স্ক্যান করবে না।
    """
    guard = _guard()
    spec = json.loads((guard.ROOT / "apps/core/openapi.json").read_text(encoding="utf-8"))
    assert "/api/admin/metrics" in spec["paths"], sorted(p for p in spec["paths"] if "metrics" in p)
    assert "get" in spec["paths"]["/api/admin/metrics"]

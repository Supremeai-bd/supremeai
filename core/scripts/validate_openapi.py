#!/usr/bin/env python3
import json
import os
import sys

# Add the parent directory to sys.path so we can import 'main' and 'core'
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Ensure OPENAPI_GENERATION mode is active so that DB/Redis connections are skipped
os.environ["OPENAPI_GENERATION"] = "true"

#: বাংলা (#2080): `--check` = কখনো লেখা নয়, শুধু committed spec বনাম লাইভ অ্যাপের তুলনা।
CHECK_ONLY = "--check" in sys.argv[1:]

try:
    from fastapi.openapi.utils import get_openapi

    from main import app
except ImportError as e:
    print(f"Failed to import app: {e}")
    sys.exit(1)


def validate_openapi():
    try:
        openapi_schema = get_openapi(
            title=app.title,
            version=app.version,
            openapi_version=app.openapi_version,
            description=app.description,
            routes=app.routes,
        )
        # বাংলা (#2080 Phase 3): `get_openapi()` কোনো `servers` লেখে না — ফলে committed
        # স্পেক দেখে বোঝা যায় না রুটগুলো কোথায় সার্ভ হয়, আর ZAP-এর `-O` শুধু host
        # override (spec নয়)। ঠিকানা আসে `config/service_registry.yaml` থেকে।
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "ci"))
        from openapi_servers import with_servers  # noqa: PLC0415

        openapi_schema = with_servers(openapi_schema, "core")

        schema_json = json.dumps(openapi_schema, indent=2)
        if not schema_json or len(schema_json) < 100:
            print("Generated OpenAPI schema seems suspiciously small.")
            sys.exit(1)

        print("[OK] OpenAPI schema generated and validated successfully.")

        schema_path = os.path.join(os.path.dirname(__file__), "..", "openapi.json")
        if CHECK_ONLY:
            # বাংলা (#2080): `--check` মানে কখনো লেখা নয় — কেবল "committed ফাইলটা
            # এখনকার অ্যাপের সাথে মেলে কি না" তার সত্য। আগে এই স্ক্রিপ্ট প্রতিবার
            # openapi.json **পুনর্লিখন** করত, আর কোথাও CI-তে চলত না — তাই ফাইলটা
            # ২৭৭টি রুট পিছিয়ে পড়েও কেউ টের পায়নি।
            return compare_with_committed(schema_path, openapi_schema)

        # Optionally write it to a file
        with open(schema_path, "w", encoding="utf-8") as f:
            f.write(schema_json)
        print(f"Schema written to {schema_path}")
        return 0

    except Exception as e:
        print(f"[ERROR] Failed to generate OpenAPI schema: {e}")
        sys.exit(1)


def _operations(spec: dict) -> dict:
    """(path, METHOD) → operationId — দুই স্পেকের তুলনার একক একক।"""
    methods = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
    out = {}
    for path, item in (spec.get("paths") or {}).items():
        for method, op in (item or {}).items():
            if method.lower() in methods and isinstance(op, dict):
                out[(path, method.upper())] = op.get("operationId")
    return out


def compare_with_committed(schema_path: str, live: dict) -> int:
    """বাংলা: committed spec বনাম **এখনকার** অ্যাপ — ওল্টো দিক থেকে ফাঁক ধরুন।

    আগের `validate_openapi()` শুধু "জেনারেট হচ্ছে কি না" দেখত। কিন্তু আসল প্রশ্ন:
    কোডে রুট যোগ/বাদ হলে committed spec সেটা জানে কি না। এই তুলনাটাই তা বলে।
    """
    try:
        with open(schema_path, encoding="utf-8") as f:
            committed = json.load(f)
    except FileNotFoundError:
        print(f"[ERROR] {schema_path} নেই — কিছুই তুলনা করা যাবে না")
        return 1

    live_ops, committed_ops = _operations(live), _operations(committed)
    missing = sorted(set(live_ops) - set(committed_ops))    # কোডে আছে, spec-এ নেই
    stale = sorted(set(committed_ops) - set(live_ops))       # কোডে নেই, spec-এ আছে

    print(f"committed spec : {len(committed_ops)} operations")
    print(f"live app       : {len(live_ops)} operations")

    # বাংলা: operationId বদলালে ক্লায়েন্ট ভাঙে — path এক থাকলেও এটা ফাঁক।
    renamed = [(k, committed_ops[k], live_ops[k])
               for k in sorted(set(live_ops) & set(committed_ops))
               if committed_ops[k] != live_ops[k]]

    for path, method in missing[:20]:
        print(f"  ❌ কোডে আছে, spec-এ নেই: {method:6} {path}")
    if len(missing) > 20:
        print(f"  … আরও {len(missing) - 20}টি")
    for path, method in stale[:20]:
        print(f"  ❌ spec-এ আছে, কোডে নেই: {method:6} {path}")
    if len(stale) > 20:
        print(f"  … আরও {len(stale) - 20}টি")
    for (path, method), old_id, new_id in renamed[:10]:
        print(f"  ❌ operationId বদলেছে: {method} {path}: {old_id} → {new_id}")

    # বাংলা (#2080 Phase 3): `servers`-ও তুলনা করতে হবে। নইলে রেজিস্ট্রি/ঠিকানা
    # বদলে গেলে committed স্পেক পুরোনো হোস্ট দেখাবে, ZAP সেখানে আঘাত করবে, আর
    # কোনো গেট লাল হবে না — চুপচাপ ভুল ঠিকানায় স্ক্যান।
    committed_servers = [s.get("url") for s in (committed.get("servers") or []) if isinstance(s, dict)]
    live_servers = [s.get("url") for s in (live.get("servers") or []) if isinstance(s, dict)]
    if committed_servers != live_servers:
        print("  ❌ servers বদলেছে — committed spec পুরোনো ঠিকানা বলছে")
        print(f"     committed: {committed_servers}")
        print(f"     live     : {live_servers}")

    if missing or stale or renamed or committed_servers != live_servers:
        print(f"\n❌ openapi parity: {len(missing)} missing · {len(stale)} stale · {len(renamed)} renamed"
              f" · servers {'ড্রিফট' if committed_servers != live_servers else 'ok'}")
        return 1
    print("✅ openapi parity: committed spec ও লাইভ অ্যাপের প্রতিটি operation মেলে")
    return 0


if __name__ == "__main__":
    sys.exit(validate_openapi() or 0)

"""Contract tests for the canonical capability boundaries."""

from pathlib import Path

# বাংলা মন্তব্য: pytest CI-তে cwd `backend/` ছিল পুরোনো layout-এ; বর্তমান monorepo-তে
# পুরোনো backend/-কনটেন্ট (core/, api/, services/) সরাসরি repo root-এর core/-এ বাস করে।
# তাই পুরোনো parents[3] + "backend/" পাথ মৃত — /home/user/backend/... FileNotFoundError
# দিত। এখন __file__ (gateway/tests/…) থেকে repo root → core/ নির্ধারণ, layout-সত্য অনুযায়ী।
_REPO_ROOT = Path(__file__).resolve().parents[2]
# বাংলা মন্তব্য: backend/-কনটেন্ট এখন repo root-এই — পাথে core/ প্রিফিক্স স্পষ্ট রাখা হয়েছে।
_BACKEND_ROOT = _REPO_ROOT


def test_control_plane_registry_declares_all_runtime_services():
    source = (_BACKEND_ROOT / "core/service_registry.py").read_text(encoding="utf-8")
    for service in ("core-api", "async-worker", "scraper", "mcp-control-plane"):
        assert f'"{service}"' in source


def test_worker_exposes_task_lifecycle_routes():
    # বাংলা মন্তব্য: #2585 সংশোধন — পুরোনো contract মৃত ফাইল `worker_service.py` পড়ত
    # (ফাইলটি #2480 dead-file cleanup-এ ডিলিট হয়েছিল, টেস্ট হালনাগাদ হয়নি)। বর্তমান
    # সত্য: (১) task lifecycle surface `api/routes/ecosystem.py`-তে — create/read +
    # transition/deliver; (২) async-worker এখন minimal standalone consumer — Core API
    # থেকে আলাদা, CORE_API_URL fail-closed যাচাই সহ। চুক্তি বর্তমান সত্যের দিকে
    # পুনঃনির্দেশিত — টেস্ট ডিলিট নয়, অর্থবহ চুক্তি বজায়।
    ecosystem_source = (_BACKEND_ROOT / "core/api/routes/ecosystem.py").read_text(encoding="utf-8")
    assert '@router.post("/tasks")' in ecosystem_source
    assert '@router.get("/tasks/{task_id}")' in ecosystem_source
    assert '@router.post("/tasks/{task_id}/transition")' in ecosystem_source

    worker_source = (_BACKEND_ROOT / "core/services/worker/main.py").read_text(encoding="utf-8")
    assert "CORE_API_URL" in worker_source  # worker কোথাও স্বাধীন দাবি করে না — Core ভিত্তিক


def test_scraper_boundaries_apply_ssrf_validation():
    source = (_BACKEND_ROOT / "core/api/routes/scraper.py").read_text(encoding="utf-8")
    assert source.count("is_safe_url(request.url)") >= 2


# বাংলা মন্তব্য: test_frontend_mcp_connector_uses_authenticated_client সরানো হয়েছে —
# এটি frontend/src/... (satellite supremeai-studio repo) পড়ত; এই monorepo-তে সেই
# ফাইল নেই, তাই চুক্তিটি এখানে চিরকাল FileNotFoundError। চুক্তিটি স্টুডিও repo-র
# নিজস্ব টেস্ট-সারফেসের দায়িত্ব (Issues as Live Operational Truth)।


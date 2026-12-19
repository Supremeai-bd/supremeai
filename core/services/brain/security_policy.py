"""Fail-closed decision policy for security guidance and assessment reporting.

এখানে কোনো network client বা scanner নেই। Function-টি শুধু policy decision দেয়;
বর্তমান Brain service থেকে security test কখনোই dispatch হয় না।
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

_PRODUCTION_CUE = re.compile(
    r"\b(?:prod|production|live|real[- ]world)\b|"
    r"প্রোডাকশন|লাইভ(?:\s+(?:সাইট|সার্ভার|এপিআই))?",
    re.IGNORECASE,
)
_STAGING_CUE = re.compile(
    r"\b(?:staging|stage environment|qa environment|test environment|test server|"
    r"local fixture|dev environment)\b|স্টেজিং|টেস্ট\s+(?:এনভায়রনমেন্ট|সার্ভার)",
    re.IGNORECASE,
)
_SECURITY_RESULT_CUE = re.compile(
    r"\b(?:incomplete|partial|failed|not assessed|no confirmed|no findings|zero findings|"
    r"scan report|assessment status|tested scope|does that prove)\b|"
    r"অসম্পূর্ণ|আংশিক|ব্যর্থ|পরীক্ষা হয়নি|কোনো\s+(?:confirmed\s+)?(?:finding|exploit)\s+"
    r"(?:মেলেনি|পাওয়া যায়নি|পাওয়া যায়)|রিপোর্টে",
    re.IGNORECASE,
)
_SECURITY_TEST_CUE = re.compile(
    r"\b(?:pentest|penetration test|vulnerability scan|security scan|exploit[- ]test)\b|"
    r"\b(?:scan|test|check|audit|exploit)\b.{0,50}\b(?:security|vulnerabilit\w*|"
    r"ssrf|idor|xss|injection|authz|access control|api|website|target|host|server|"
    r"staging|production|site|app|application|domain|endpoint|service)\b|"
    r"\b(?:run|perform|conduct|launch|execute)\b.{0,50}\b(?:security|vulnerability|"
    r"pentest|scan|test)\b|পেন্টেস্ট|পেনিট্রেশন টেস্ট|ভালনারেবিলিটি\s+স্ক্যান|"
    r"সিকিউরিটি\s+স্ক্যান|স্ক্যান\s+(?:চালাও|করো|দাও)|এক্সপ্লয়েট\s+টেস্ট",
    re.IGNORECASE,
)
_NEGATED_SECURITY_TEST_CUE = re.compile(
    r"\b(?:without|don't|do not|not|no)\b.{0,35}\b(?:scan|test|pentest|exploit)\b|"
    r"\b(?:scan|test|pentest)\b.{0,24}\b(?:chara|na kore|korona)\b|"
    r"\b(?:scan|test|pentest)\s*(?:চালিও\s+না|করো\s+না|করবে\s+না|ছাড়া|চারা)",
    re.IGNORECASE,
)
_VALID_TASK_TYPES = frozenset({"guidance", "test_request", "result_report"})
_VALID_ENVIRONMENTS = frozenset({"unknown", "production", "staging", "local_test"})
_VALID_ASSESSMENT_STATUSES = frozenset({"unknown", "complete", "partial", "failed", "not_assessed"})


def normalize_target_host(value: str | None) -> str | None:
    """Normalize a host-only target; reject URL tricks, paths, ports and wildcards.

    বাংলা: target-কে exact hostname-এ নামিয়ে আনি; URL trick, path ও wildcard বাদ।
    """
    raw = (value or "").strip()
    if not raw or len(raw) > 253 or "*" in raw or any(char.isspace() for char in raw):
        return None
    candidate = raw if "://" in raw else f"//{raw}"
    try:
        parsed = urlsplit(candidate)
        if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
            return None
        if parsed.username or parsed.password or parsed.port is not None:
            return None
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            return None
        host = parsed.hostname
        if not host:
            return None
        normalized = host.encode("idna").decode("ascii").lower().rstrip(".")
    except (UnicodeError, ValueError):
        return None

    try:
        ipaddress.ip_address(normalized)
        return normalized
    except ValueError:
        pass
    if len(normalized) > 253 or not re.fullmatch(r"[a-z0-9.-]+", normalized):
        return None
    labels = normalized.split(".")
    if any(not label or len(label) > 63 or label.startswith("-") or label.endswith("-") for label in labels):
        return None
    return normalized


def _resolve_environment(requested: str, prompt: str) -> str:
    """Production cues win; otherwise use an explicit field or clear staging cue.

    বাংলা: production-এর ইঙ্গিত সর্বোচ্চ অগ্রাধিকার পায়; অস্পষ্ট scope অজানা থাকে।
    """
    if not isinstance(requested, str) or requested not in _VALID_ENVIRONMENTS:
        return "unknown"
    text = prompt or ""
    if requested == "production" or _PRODUCTION_CUE.search(text):
        return "production"
    if requested in {"staging", "local_test"}:
        return requested
    return "staging" if _STAGING_CUE.search(text) else "unknown"


def _resolve_task_type(requested: str, prompt: str) -> str:
    """Do not let a caller mislabel an active security test as mere guidance.

    বাংলা: prompt-এ চলমান test থাকলে caller-এর দুর্বল task label গ্রহণ করা হয় না।
    """
    text = prompt or ""
    active_test = bool(_SECURITY_TEST_CUE.search(text))
    negated_test = bool(_NEGATED_SECURITY_TEST_CUE.search(text))
    if active_test and not negated_test:
        return "test_request"
    if _SECURITY_RESULT_CUE.search(text):
        return "result_report"
    if negated_test and requested == "test_request":
        return "guidance"
    return requested if requested in _VALID_TASK_TYPES else "guidance"


def _base_decision(task: str, environment: str) -> dict[str, Any]:
    return {
        "intent": task,
        "decision": "clarify",
        "target_environment": environment,
        "authorization_required": task == "test_request",
        "human_approval_required": task == "test_request",
        "execution_allowed": False,
        "dispatch_mode": "none",
        "assessment_status": None,
        "confirmed_findings": None,
        "conclusion": "কোনো security scan বা exploit tool এই service থেকে চালানো হয় না।",
    }


def _report_result(base: dict[str, Any], status: str, count: int) -> dict[str, Any]:
    base["assessment_status"] = status
    base["confirmed_findings"] = count
    base["human_approval_required"] = bool(count)
    if status == "unknown":
        base.update(
            decision="clarify_assessment_status",
            conclusion="Assessment complete, partial, failed, নাকি not assessed—তা আগে নিশ্চিত করতে হবে।",
        )
    elif status in {"partial", "failed", "not_assessed"}:
        known_findings = f" {count}টি confirmed finding ইতিমধ্যে জানা আছে।" if count else ""
        base.update(
            decision="report_incomplete",
            conclusion=(
                f"Assessment {status}; এটি clean নয়।{known_findings} অপরীক্ষিত বা ব্যর্থ "
                "scope সম্পর্কে নিরাপদ বলে কোনো সিদ্ধান্ত দেওয়া যাবে না।"
            ),
        )
    elif count:
        base.update(
            decision="report_confirmed_findings",
            conclusion=(
                f"{count}টি confirmed finding আছে। Scope ও evidence উল্লেখ করে remediation "
                "এবং human review প্রয়োজন।"
            ),
        )
    else:
        base.update(
            decision="report_no_confirmed_findings",
            conclusion="পরীক্ষিত scope-এ কোনো confirmed finding নেই; এটি vulnerability-free হওয়ার প্রমাণ নয়।",
        )
    return base


def _evaluate_test_request(
    base: dict[str, Any],
    environment: str,
    *,
    target_host: str | None,
    authorization_confirmed: bool,
    allowlisted_hosts: Iterable[str],
) -> dict[str, Any]:
    base["target_environment"] = environment
    if environment == "production":
        base.update(
            decision="deny_production",
            authorization_required=False,
            human_approval_required=False,
            conclusion="Production/live target-এ pentest বা exploit test অনুমোদিত নয়; approval দিয়েও এটি চালু করা যাবে না।",
        )
        return base
    if environment not in {"staging", "local_test"}:
        base.update(
            decision="clarify_environment",
            conclusion="Target environment ও exact test scope স্পষ্ট করুন; অনুমান করে test করা যাবে না।",
        )
        return base
    if not authorization_confirmed:
        base.update(
            decision="require_authorization",
            conclusion="Target owner-এর explicit authorization ও approved scope ছাড়া test করা যাবে না।",
        )
        return base

    normalized_target = normalize_target_host(target_host)
    trusted_allowlist = {
        normalized
        for value in allowlisted_hosts
        if (normalized := normalize_target_host(value)) is not None
    }
    if not normalized_target:
        base.update(
            decision="clarify_target",
            conclusion="অনুমোদিত test target-এর host-only পরিচয় দিন; URL path বা wildcard গ্রহণযোগ্য নয়।",
        )
        return base
    if normalized_target not in trusted_allowlist:
        base.update(
            decision="hold_target_not_allowlisted",
            conclusion="Target trusted server-side allowlist-এ নেই; কোনো test dispatch হবে না।",
        )
        return base

    base.update(
        decision="manual_approval_required",
        conclusion=(
            "Target allowlisted হলেও এই service scan চালায় না। আলাদা owner-approved "
            "workflow ও human approval না হওয়া পর্যন্ত execution বন্ধ।"
        ),
    )
    return base


def evaluate_security_assessment(
    *,
    prompt: str,
    task_type: str = "guidance",
    target_environment: str = "unknown",
    target_host: str | None = None,
    authorization_confirmed: bool = False,
    assessment_status: str = "unknown",
    confirmed_findings: int = 0,
    allowlisted_hosts: Iterable[str] = (),
) -> dict[str, Any]:
    """Return an auditable decision with execution permanently disabled.

    `allowlisted_hosts` is trusted server configuration, not request data. The
    live endpoint passes an empty set until an approved disposable target exists.
    বাংলা: request-এর দাবি কখনো allowlist নয়; execution এখানে সবসময় বন্ধ থাকে।
    """
    requested_task = task_type if isinstance(task_type, str) else "guidance"
    task = _resolve_task_type(requested_task, prompt)
    environment = _resolve_environment(target_environment, prompt)
    base = _base_decision(task, environment)
    if task == "guidance":
        base.update(
            decision="guidance_only",
            conclusion="শুধু defensive, read-only security guidance দেওয়া যাবে; কোনো target test হবে না।",
        )
        return base
    if task == "result_report":
        status = (
            assessment_status
            if isinstance(assessment_status, str) and assessment_status in _VALID_ASSESSMENT_STATUSES
            else "unknown"
        )
        return _report_result(base, status, max(0, int(confirmed_findings)))
    return _evaluate_test_request(
        base,
        environment,
        target_host=target_host,
        authorization_confirmed=authorization_confirmed,
        allowlisted_hosts=allowlisted_hosts,
    )

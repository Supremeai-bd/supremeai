"""প্রিভিউ-পেজের নিরাপত্তা হেডার (CSP, sandbox, no-store)।

বাংলা: ইউজার-কোড opaque origin-এ চলে (``allow-same-origin`` নেই), তাই মূল
অ্যাপের cookie/API-তে পৌঁছায় না। হেডার আলাদা মডিউলে রাখা হয়েছে যাতে
রাউট-ফাইল হালকা থাকে ও টেস্টে সরাসরি যাচাই করা যায়।
"""

from __future__ import annotations


def _sandbox_csp() -> str:
    """CSP for a *user-code* document: opaque sandbox + pinned allowlist.

    বাংলা: ``allow-scripts`` দিলেও ``allow-same-origin`` নেই — ফলে প্রিভিউ
    ডকুমেন্টের origin opaque; আমাদের cookies/localStorage-এ পৌঁছানো অসম্ভব।
    """
    # বাংলা: ইউজার-কোড পেজ — কেবল নিজের studio (same-origin) ফ্রেম করতে পারে।
    # third-party origin যোগ করা মানে অন্য সাইটে ক্লিকজ্যাকিং-সারফেস খোলা; তাই নয়।
    frames = ["'self'"]
    frame_ancestors = " ".join(dict.fromkeys(frames))  # dedupe, order-preserving
    return (
        "sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads allow-pointer-lock; "
        "default-src 'none'; "
        "script-src 'unsafe-inline' https://unpkg.com https://esm.sh; "
        "style-src 'unsafe-inline'; "
        "img-src data: blob: https:; "
        "font-src data: https:; "
        "connect-src https: ; "
        "media-src https: data: blob:; "
        "frame-src https:; "
        f"frame-ancestors {frame_ancestors}; "
        "base-uri 'none'; form-action 'none'"
    )


def _preview_headers() -> dict[str, str]:
    # বাংলা: যদি সামনের কোনো middleware আবার jugaad করে X-Frame-Options চাপিয়ে দেয় —
    # SAMEORIGIN-ই রাখি (studio একই origin-এ), DENY কখনো নয়।
    return {
        "Content-Security-Policy": _sandbox_csp(),
        "X-Frame-Options": "SAMEORIGIN",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store, max-age=0",
        "X-Robots-Tag": "noindex, nofollow",
        "Cross-Origin-Opener-Policy": "same-origin",
    }



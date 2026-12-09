"""অফলাইন Tailwind সাবসেট — ভাগ token টেবিল.

বাংলা মন্তব্য
==============
লাইভ-প্রিভিউ কোনো CDN বান্ডল নামায় না; প্রজেক্টে যে utility ক্লাসগুলো
*আসলে ব্যবহৃত* হয়েছে সেগুলোর CSS এখানে তৈরি হয়। প্যাকেজটি ইচ্ছাকৃতভাবে
ভাগ করা: token টেবিল, রানটাইম ধ্রুবক, এবং declaration-রেজোলিউশন আলাদা —
নাহলে এক ফাইলই ৬৮০+ লাইনের monolith হয়ে যায় (repo-র new-code budget)।
"""

from __future__ import annotations

# ── Tokens ───────────────────────────────────────────────────────────────
_SPACING: dict[str, str] = {
    "0": "0px",
    "px": "1px",
    "0.5": "0.125rem",
    "1": "0.25rem",
    "1.5": "0.375rem",
    "2": "0.5rem",
    "2.5": "0.625rem",
    "3": "0.75rem",
    "3.5": "0.875rem",
    "4": "1rem",
    "5": "1.25rem",
    "6": "1.5rem",
    "7": "1.75rem",
    "8": "2rem",
    "9": "2.25rem",
    "10": "2.5rem",
    "11": "2.75rem",
    "12": "3rem",
    "14": "3.5rem",
    "16": "4rem",
    "20": "5rem",
    "24": "6rem",
    "28": "7rem",
    "32": "8rem",
    "36": "9rem",
    "40": "10rem",
    "44": "11rem",
    "48": "12rem",
    "52": "13rem",
    "56": "14rem",
    "60": "15rem",
    "64": "16rem",
    "72": "18rem",
    "80": "20rem",
    "96": "24rem",
}

_COLORS: dict[str, str] = {
    "transparent": "transparent",
    "current": "currentColor",
    "inherit": "inherit",
    "white": "#ffffff",
    "black": "#000000",
    "slate-50": "#f8fafc", "slate-100": "#f1f5f9", "slate-200": "#e2e8f0", "slate-300": "#cbd5e1",
    "slate-400": "#94a3b8", "slate-500": "#64748b", "slate-600": "#475569", "slate-700": "#334155",
    "slate-800": "#1e293b", "slate-900": "#0f172a", "slate-950": "#020617",
    "gray-50": "#f9fafb", "gray-100": "#f3f4f6", "gray-200": "#e5e7eb", "gray-300": "#d1d5db",
    "gray-400": "#9ca3af", "gray-500": "#6b7280", "gray-600": "#4b5563", "gray-700": "#374151",
    "gray-800": "#1f2937", "gray-900": "#111827", "gray-950": "#030712",
    "zinc-50": "#fafafa", "zinc-100": "#f4f4f5", "zinc-200": "#e4e4e7", "zinc-300": "#d4d4d8",
    "zinc-400": "#a1a1aa", "zinc-500": "#71717a", "zinc-600": "#52525b", "zinc-700": "#3f3f46",
    "zinc-800": "#27272a", "zinc-900": "#18181b", "zinc-950": "#09090b",
    "neutral-100": "#f5f5f5", "neutral-200": "#e5e5e5", "neutral-400": "#a3a3a3",
    "neutral-500": "#737373", "neutral-700": "#404040", "neutral-800": "#262626", "neutral-900": "#171717",
    "red-50": "#fef2f2", "red-100": "#fee2e2", "red-200": "#fecaca", "red-300": "#fca5a5",
    "red-400": "#f87171", "red-500": "#ef4444", "red-600": "#dc2626", "red-700": "#b91c1c",
    "red-800": "#991b1b", "red-900": "#7f1d1d",
    "orange-50": "#fff7ed", "orange-100": "#ffedd5", "orange-300": "#fdba74", "orange-400": "#fb923c",
    "orange-500": "#f97316", "orange-600": "#ea580c", "orange-700": "#c2410c",
    "amber-50": "#fffbeb", "amber-100": "#fef3c7", "amber-200": "#fde68a", "amber-300": "#fcd34d",
    "amber-400": "#fbbf24", "amber-500": "#f59e0b", "amber-600": "#d97706", "amber-700": "#b45309",
    "yellow-300": "#fde047", "yellow-400": "#facc15", "yellow-500": "#eab308",
    "lime-400": "#a3e635", "lime-500": "#84cc16",
    "green-50": "#f0fdf4", "green-100": "#dcfce7", "green-200": "#bbf7d0", "green-300": "#86efac",
    "green-400": "#4ade80", "green-500": "#22c55e", "green-600": "#16a34a", "green-700": "#15803d",
    "emerald-50": "#ecfdf5", "emerald-100": "#d1fae5", "emerald-300": "#6ee7b7", "emerald-400": "#34d399",
    "emerald-500": "#10b981", "emerald-600": "#059669", "emerald-700": "#047857",
    "teal-400": "#2dd4bf", "teal-500": "#14b8a6", "teal-600": "#0d9488",
    "cyan-300": "#67e8f9", "cyan-400": "#22d3ee", "cyan-500": "#06b6d4", "cyan-600": "#0891b2",
    "sky-50": "#f0f9ff", "sky-100": "#e0f2fe", "sky-300": "#7dd3fc", "sky-400": "#38bdf8",
    "sky-500": "#0ea5e9", "sky-600": "#0284c7", "sky-700": "#0369a1",
    "blue-50": "#eff6ff", "blue-100": "#dbeafe", "blue-200": "#bfdbfe", "blue-300": "#93c5fd",
    "blue-400": "#60a5fa", "blue-500": "#3b82f6", "blue-600": "#2563eb", "blue-700": "#1d4ed8",
    "blue-800": "#1e40af", "blue-900": "#1e3a8a",
    "violet-100": "#ede9fe", "violet-200": "#ddd6fe", "violet-500": "#8b5cf6", "violet-600": "#7c3aed",
    "violet-700": "#6d28d9", "violet-900": "#4c1d95",
    "rose-50": "#fff1f2", "rose-100": "#ffe4e6", "rose-200": "#fecdd3", "rose-300": "#fda4af",
    "rose-500": "#f43f5e", "rose-600": "#e11d48", "rose-700": "#be123c",
    "indigo-50": "#eef2ff", "indigo-100": "#e0e7ff", "indigo-300": "#a5b4fc", "indigo-400": "#818cf8",
    "indigo-500": "#6366f1", "indigo-600": "#4f46e5", "indigo-700": "#4338ca", "indigo-900": "#312e81", "indigo-950": "#1e1b4b",
    "violet-300": "#c4b5fd", "violet-400": "#a78bfa", "violet-500": "#8b5cf6", "violet-600": "#7c3aed",
    "purple-400": "#c084fc", "purple-500": "#a855f7", "purple-600": "#9333ea", "purple-700": "#7e22ce",
    "fuchsia-400": "#e879f9", "fuchsia-500": "#d946ef", "fuchsia-600": "#c026d3",
    "pink-400": "#f472b6", "pink-500": "#ec4899", "pink-600": "#db2777",
    "rose-50": "#fff1f2", "rose-100": "#ffe4e6", "rose-300": "#fda4af", "rose-400": "#fb7185",
    "rose-500": "#f43f5e", "rose-600": "#e11d48",
}

_FONT_SIZES: dict[str, tuple[str, str]] = {
    "xs": ("0.75rem", "1rem"),
    "sm": ("0.875rem", "1.25rem"),
    "base": ("1rem", "1.5rem"),
    "lg": ("1.125rem", "1.75rem"),
    "xl": ("1.25rem", "1.75rem"),
    "2xl": ("1.5rem", "2rem"),
    "3xl": ("1.875rem", "2.25rem"),
    "4xl": ("2.25rem", "2.5rem"),
    "5xl": ("3rem", "1"),
    "6xl": ("3.75rem", "1"),
    "7xl": ("4.5rem", "1"),
    "8xl": ("6rem", "1"),
    "9xl": ("8rem", "1"),
}

_SHADOWS: dict[str, str] = {
    "sm": "0 1px 2px 0 rgb(0 0 0 / 0.05)",
    "": "0 1px 3px 0 rgb(0 0 0 / 0.1), 0 1px 2px -1px rgb(0 0 0 / 0.1)",
    "md": "0 4px 6px -1px rgb(0 0 0 / 0.1), 0 2px 4px -2px rgb(0 0 0 / 0.1)",
    "lg": "0 10px 15px -3px rgb(0 0 0 / 0.1), 0 4px 6px -4px rgb(0 0 0 / 0.1)",
    "xl": "0 20px 25px -5px rgb(0 0 0 / 0.1), 0 8px 10px -6px rgb(0 0 0 / 0.1)",
    "2xl": "0 25px 50px -12px rgb(0 0 0 / 0.25)",
    "none": "none",
}

_RADIUS: dict[str, str] = {
    "none": "0px",
    "sm": "0.125rem",
    "": "0.25rem",
    "md": "0.375rem",
    "lg": "0.5rem",
    "xl": "0.75rem",
    "2xl": "1rem",
    "3xl": "1.5rem",
    "full": "9999px",
}


_BORDER_STYLES: dict[str, str] = {
    "border-solid": "solid",
    "border-dashed": "dashed",
    "border-dotted": "dotted",
    "border-double": "double",
    "border-none": "none",
}


_ANIMATIONS: dict[str, str] = {
    "animate-none": "none",
    "animate-spin": "tw-spin 1s linear infinite",
    "animate-pulse": "tw-pulse 2s cubic-bezier(.4,0,.6,1) infinite",
    "animate-bounce": "tw-bounce 1s infinite",
    "animate-ping": "tw-ping 1s cubic-bezier(0,0,.2,1) infinite",
    "animate-ping-slow": "tw-ping 2s cubic-bezier(0,0,.2,1) infinite",
}

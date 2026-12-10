"""TypeScript / TSX → JavaScript — পাইপলাইন (transpile-only)।

বাংলা: esbuild/Vite-এর মতোই শুধু টাইপ মুছি — টাইপ-চেক করি না। অ্যানোটেশন
স্ক্যানার আলাদা (:mod:`typescript_scan`); এখানে শুধু ধাপের ক্রম।
"""

from __future__ import annotations

import re

from core.services.preview.typescript_scan import (  # noqa: F401 — re-export
    _IDENT,
    _TS_MODIFIERS,
    _GENERIC_TYPE_DECL,
    _VAR_DECL_RE,
    _find_brace_end,
    _looks_like_param_list,
    _matching,
    _split_top_level,
    _strip_interfaces,
    _strip_object_type_aliases,
    _strip_one_param_list,
    _strip_param_types,
    _strip_variable_type_annotations,
    _top_level_index,
    _ts_enum_to_object,
)


def _strip_ts_types(code: str) -> str:
    """Best-effort TS → JS (transpile-only). Real TSC type-checking নয়।

    কাজের ক্রম (Important — order matters):
      1. ``import type`` ও ``export type`` লাইন / ``type``/``interface`` ডিক্লারেশন বাদ
      2. ``as const`` / ``as Type`` কাস্ট বাদ
      3. ``satisfies Type`` বাদ
      4. ``!`` non-null assertion (``x!.y``) বাদ
      5. ফাংশন প্যারাম / ভ্যারিয়েবলের টাইপ-অ্যানোটেশন বাদ
      6. generic type argument (``useState<number>``) বাদ
      7. access modifiers, ``enum`` → object
    """
    out = code

    # 1) type-only constructs
    #
    # বাংলা (গুরুত্বপূর্ণ ক্রম): ব্রেস-যুক্ত alias/interface **আগে** কাটি (ব্রেস-
    # ম্যাচিং), তারপর এক-লাইনের ``export type X = …;`` লাইন। উল্টো করলে
    # ``export type Current = {`` শুধু হেডার-লাইন মুছে যেত আর টাইপ-বডি
    # orphan হয়ে সিনট্যাক্স-এরর দিত। লাইন-ম্যাচিং regex-এ ``\s*`` নয়,
    # ``[ \t]*`` — নইলে MULTILINE-এ newline পেরিয়ে যায়।
    out = _strip_object_type_aliases(out)
    out = _strip_interfaces(out)
    out = re.sub(
        r"^[ \t]*(?:import|export)\s+type\b[^;\n]*;?[ \t]*$",
        "",
        out,
        flags=re.MULTILINE,
    )
    out = re.sub(
        r"^[ \t]*(?:export\s+)?type\s+" + _IDENT + r"[ \t]*(?:<[^>\n]*>)?[ \t]*=[^;\n]*;?[ \t]*$",
        "",
        out,
        flags=re.MULTILINE,
    )
    # declare module / declare global / declare function
    out = re.sub(r"^\s*declare\s+[\s\S]*?;\s*$", "", out, flags=re.MULTILINE)

    # 2/3) casts
    out = re.sub(r"\s+as\s+const\b", "", out)
    # `as Type` এক্সপ্রেশন-কাস্ট: ভেতরে space/`,` থাকলে ও পিছনে `=>`/`{`/`)`/`;`/`,`/`]`
    # থাকলেই কাটি — নইলে `list.map((t) as T)`-জাতীয় ভুল-কাটার ঝুঁকি।
    out = re.sub(
        r"\s+as\s+" + _IDENT + r"(?:<[^>\n]*>)?(?:\[\])*(?:\s*\|\s*" + _IDENT + r"(?:\[\])*)*"
        r"(?=\s*(?:=>|[;,)\]}\n]|$))",
        "",
        out,
    )
    out = re.sub(r"\s+satisfies\s+[A-Za-z_$][\w$.]*(?:<[^>\n]*>)?", "", out)

    # 4) non-null assertion (`x!`, `foo()!`, `'str'!`) — কেবল তখনই কাটি যখন পরে
    #    স্পষ্ট টার্মিনেটর; `!==` / `!` negation কখনো নয়।
    out = re.sub(r"([\w$\)\]'\"])\!(?=\s*[.,;)\]}])", r"\1", out)
    out = re.sub(r"([\w$\)\]'\"])\!(?=\s*\n)", r"\1", out)
    out = re.sub(r"([\w$\)\]])\!(?=\.)", r"\1", out)

    # 5) ফাংশন প্যারাম + ভ্যারিয়েবল টাইপ-অ্যানোটেশন
    out = _strip_variable_type_annotations(out)
    out = _strip_param_types(out)
    # ফাংশন রিটার্ন টাইপ:  `function f(a): Type {`  /  `const f = (a): Type =>`
    # ১) object-shaped return type (`): { a: string } {`)
    out = re.sub(r"(\)\s*)\:\s*\{[^{}]*\}\s*(?=(?:=>|\{))", r"\1 ", out)
    # ২) সাধারণ/union/generic return type
    out = re.sub(
        r"(\)\s*)\:\s*(?:[A-Za-z_$][\w$.<>\[\]|&\s,]*?)(?=\s*(?:=>|\{))",
        r"\1 ",
        out,
    )
    # class property types (`foo: string;`) — শুধু ডিক্লারেশন-অনুভূতি
    out = re.sub(
        r"^(\s*)(?:public\s+|private\s+|protected\s+|readonly\s+)*(" + _IDENT + r")\s*\?\s*:\s*[^=;\n]+(?=;)",
        r"\1\2",
        out,
        flags=re.MULTILINE,
    )
    # optional param / property (`x?:`) → `x:`
    out = re.sub(r"(\b" + _IDENT + r")\?\s*:", r"\1:", out)
    out = re.sub(r"(\b" + _IDENT + r")\?(?=\s*[,)])", r"\1", out)

    # 6) generic type arguments on calls/classes (heuristic)
    out = re.sub(
        r"(\b[A-Za-z_$][\w$.]*)<(\s*[A-Za-z_$][\w$.\[\]|&, <>{}:]*?)>(?=\s*[([.])",
        r"\1",
        out,
    )
    out = re.sub(
        r"(useState|useRef|useMemo|useCallback|createContext|useReducer|forwardRef|memo)"
        r"<[^>\n]*>(?=\s*\()",
        r"\1",
        out,
    )

    # 7) enum → plain object
    out = _ts_enum_to_object(out)
    out = _TS_MODIFIERS.sub("", out)

    # খালি লাইন-স্তূপ পরিষ্কার
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out

"""বাংলা: static label-policy reader; public mirror একই file/data পায় Rule-10 patch-এ।"""
from __future__ import annotations

import json
import re
from pathlib import Path

POLICY = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
#: বাংলা: `human` = নতুন লেবেল তৈরির ক্যানন পুল; `existing_human` = retired-সহ
#: পূর্ণ তালিকা। ইস্যুতে আগে থেকে থাকা `area:mcp`/`P1-major`-কে "অচেনা নতুন লেবেল"
#: বলা ভুল ছিল (#2063) — retired মানে নতুন তৈরি কোরো না, চেনা বন্ধ করো না।
HUMAN = frozenset(name for names in POLICY['human'].values() for name in names)
EXISTING_HUMAN = frozenset(
    name for names in (POLICY.get('existing_human') or POLICY['human']).values() for name in names
)
CANONICAL = {name.casefold(): name for name in HUMAN}
ALIASES = POLICY['aliases']
SYSTEM = frozenset(POLICY['system_exact'])
PATTERNS = tuple(re.compile(pattern) for pattern in POLICY['system_patterns'])
#: বাংলা (#2049): প্যাটার্ন + তার ঘোষিত সদস্য একসাথে। আগে খালি প্যাটার্নই যথেষ্ট ধরা
#: হতো, ফলে `queue:rank-99` (ভুল) আর `queue:rank-1` (সঠিক) সমান "বৈধ" হয়ে যেত।
FAMILIES = tuple((re.compile(family['pattern']), tuple(family['members'])) for family in POLICY.get('families') or [])


#: বাংলা: যে পরিবার বাড়ানোই স্বাভাবিক (মাপার একক নিজেই), আর যেগুলোতে নতুন সদস্য
#: মানে নীরব টাইপো (`queue:rank-99`)। এই শ্রেণিবিভাগ SSOT-এর `families` মার্কার থেকে
#: আসে, কোডে আলাদা তালিকা নয়।
ADMITTING_PATTERNS = tuple(
    re.compile(family['pattern']) for family in POLICY.get('families') or [] if family.get('admits_new')
)


def family_members(name: str) -> set[str] | None:
    """বাংলা: `name` কোন পরিবারের, তার ঘোষিত সদস্য-তালিকা; না মিললে None।"""
    for pattern, members in FAMILIES:
        if pattern.fullmatch(name):
            return set(members)
    return None


class LabelPolicyError(ValueError):
    """বাংলা: অনুমোদন ছাড়া নতুন vocabulary/contradictory human type নয়।"""


def normalize_labels(labels: list[str]) -> list[str]:
    """বাংলা: কেবল নিশ্চিত type aliases; priority/risk/ambiguous area অপরিবর্তিত।"""
    protected = any(isinstance(name, str) and name.strip().casefold() in POLICY['protected_labels'] for name in labels)
    result = []
    seen = set()
    for label in labels:
        if not isinstance(label, str):
            raise LabelPolicyError('Label names must be strings')
        name = label.strip()
        name = name if protected else ALIASES.get(name.casefold(), CANONICAL.get(name.casefold(), name))
        if name and name.casefold() not in seen:
            result.append(name)
            seen.add(name.casefold())
    return result


def validate_new_labels(labels: list[str], existing: set[str] | frozenset[str]) -> list[str]:
    """বাংলা: সম্পূর্ণ batch যাচাই আগে; পুরোনো machine contracts হারানো নয়।"""
    normalized = normalize_labels(labels)
    known = {name.casefold() for name in existing}
    # বাংলা: নতুন সৃষ্টির যোগ্যতা — (ক) HUMAN/SYSTEM-এ আছে, (খ) তার পরিবার ঘোষিত আর
    # সে সেই পরিবারের সদস্য, নয়তো (গ) পরিবারহীন প্যাটার্ন (value-লেবেল)। শুধু
    # "প্যাটার্নে মেলে" নয়: `queue:rank-99` আর তার পরিবারে নেই, তাই প্রত্যাখ্যাত।
    def admissible(name: str) -> bool:
        if name in HUMAN or name in EXISTING_HUMAN or name in SYSTEM:
            return True
        if any(pattern.fullmatch(name) for pattern in ADMITTING_PATTERNS):
            # বাংলা: নতুন সদস্য — প্যাটার্নে মিললেই চলবে, কারণ এই পরিবারগুলো মাপার
            # একক নিজেই (গ্রুপ/সিকোয়েন্স), তালিকা বাড়ানোই স্বাভাবিক ব্যবহার।
            return True
        members = family_members(name)
        if members is not None:
            # বাংলা: ঘোষিত পরিবার (queue:rank-*) — সদস্য না হলে প্রত্যাখ্যান।
            # নইলে `queue:rank-100` টাইপো নীরবে সমান্তরাল র্যাঙ্ক-সিঁড়ি বানায়।
            return name in members
        return any(pattern.fullmatch(name) for pattern in PATTERNS)

    rejected = [name for name in normalized if name.casefold() not in known and not admissible(name)]
    if rejected:
        raise LabelPolicyError('Unapproved new label definitions: ' + ', '.join(rejected))
    # বাংলা: migrated human types conflict হলে guessing/last-wins নয়; legacy
    # type:ledger/platform-alert/security-কে এখানে human alias ধরা হচ্ছে না।
    types = set(normalized) & set(POLICY['human']['type'])
    if len(types) > 1:
        raise LabelPolicyError('Conflicting canonical human types: ' + ', '.join(sorted(types)))
    return normalized

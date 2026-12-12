"""বাংলা: লেবেল-SSOT পড়ার নীতি (labels.yml থেকে ``Policy``) — #1969 cycle break.

আগে ``Policy`` ``label_invariant_guard.py``-এ ছিল এবং ``label_github_io``
সেখান থেকে ``Policy`` import করত — ফলে
``label_github_io ↔ label_invariant_guard`` import cycle। নিউট্রাল
মডিউলে সরানোর পর প্রতিটি কল-সাইট থেকে একদিকের তীর:

* ``label_github_io``  → ``label_policy`` (Policy)
* ``label_invariant_guard`` → ``label_github_io`` (fetch_open_items)
                            + ``label_policy`` (Policy, SSOT)

``label_invariant_guard.Policy`` নামটি re-export হিসেবে টিকে আছে
(পুরনো importer/টেস্ট অক্ষত)।
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SSOT = REPO_ROOT / "config" / "labels.yml"


@dataclass
class Policy:
    """বাংলা: SSOT থেকে তৈরি মাপার-নীতি (labels.yml-ই একমাত্র সত্য)।"""

    axes: dict[str, dict] = field(default_factory=dict)
    lifecycle: dict[str, dict] = field(default_factory=dict)
    label_axis: dict[str, str] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)
    value_labels: list[tuple[str, str, re.Pattern]] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path = SSOT) -> "Policy":
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        policy = cls(axes=data["axes"], aliases=dict(data.get("aliases") or {}),
                     lifecycle={entry["name"]: entry for entry in data["labels"]})
        for entry in data["labels"]:
            policy.label_axis[entry["name"]] = entry["axis"]
            if entry.get("value"):
                policy.value_labels.append((entry["name"], entry["axis"], re.compile(entry["value_pattern"])))
        return policy

    def retired_names(self, axis: str | None = None) -> set[str]:
        """বাংলা: SSOT-এ অবসর ঘোষিত নাম (alias হয়ে ক্যাননে যায়, কিন্তু ফিল্ডে থাকতে পারে)।"""
        return {
            name for name, record in self.lifecycle.items()
            if (record.get("lifecycle") or record.get("status")) == "retired"
            and (axis is None or record.get("axis") == axis)
        }

    def canonical(self, name: str) -> str:
        """বাংলা: alias হলে ক্যাননে; case-insensitive (GitHub-ও তাই)।"""
        folded = name.casefold()
        for source, target in self.aliases.items():
            if source.casefold() == folded:
                return target
        for declared in self.label_axis:
            if declared.casefold() == folded:
                return declared
        return name

    def axis_of(self, name: str) -> str | None:
        canonical = self.canonical(name)
        if canonical in self.label_axis:
            return self.label_axis[canonical]
        for pattern_name, axis, pattern in self.value_labels:
            if pattern.fullmatch(canonical):
                return axis
        return None

    def members_of(self, axis: str, labels: list[str]) -> list[str]:
        return sorted(name for name in labels if self.axis_of(name) == axis)

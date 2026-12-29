"""YAML/JSON Recipe workflows (Goose recipes-এর ধারণার নিজস্ব বাস্তবায়ন)।

Recipe = শেয়ারযোগ্য, reproducible অটোমেশন ধাপের তালিকা:
  title, description, parameters[{name, required, default}], steps[{tool, arguments}]

SupremeAI-এ বাস্তব জায়গা: apps/core/skills/ ও Prompt Library (#427-এর সাথে) —
skill catalog-এর পাশাপাশি recipe catalog হিসেবে।

Loader: PyYAML থাকলে YAML, না থাকলে JSON (stdlib) — দুটোই একই অভ্যন্তরীণ রূপ দেয়।
Runner: step-গুলো ক্রমে চালায়, `{param}` placeholder parameter দিয়ে ভরে,
প্রতিটা step-এর ফলাফল run-record-এ রাখে। কোনো step fail করলে থামে (silent continue নয়)।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_RECIPES_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import json
from collections.abc import Callable
from dataclasses import dataclass, field


class RecipeError(ValueError):
    pass


@dataclass
class RecipeParameter:
    name: str
    required: bool = True
    default: str = ""


@dataclass
class RecipeStep:
    tool: str
    arguments: dict = field(default_factory=dict)


@dataclass
class Recipe:
    title: str
    description: str = ""
    parameters: list[RecipeParameter] = field(default_factory=list)
    steps: list[RecipeStep] = field(default_factory=list)
    extensions: list[str] = field(default_factory=list)  # প্রয়োজনীয় MCP/tool গোষ্ঠী (তথ্য হিসেবে)

    @classmethod
    def from_dict(cls, d: dict) -> Recipe:
        if not isinstance(d, dict) or "title" not in d:
            raise RecipeError("recipe-এ 'title' বাধ্যতামূলক")
        params = []
        for p in d.get("parameters", []) or []:
            if isinstance(p, str):
                params.append(RecipeParameter(name=p, required=True))
            else:
                params.append(RecipeParameter(name=p["name"], required=bool(p.get("required", True)),
                                              default=str(p.get("default", ""))))
        steps = []
        for s in d.get("steps", []) or []:
            if not isinstance(s, dict) or "tool" not in s:
                raise RecipeError("প্রতিটা step-এ 'tool' বাধ্যতামূলক")
            steps.append(RecipeStep(tool=s["tool"], arguments=dict(s.get("arguments", {}) or {})))
        return cls(title=d["title"], description=d.get("description", ""),
                   parameters=params, steps=steps, extensions=list(d.get("extensions", []) or []))

    def resolve_parameters(self, provided: dict[str, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for p in self.parameters:
            if p.name in provided and provided[p.name] != "":
                out[p.name] = provided[p.name]
            elif p.default:
                out[p.name] = p.default
            elif p.required:
                raise RecipeError(f"required parameter '{p.name}' দেওয়া হয়নি")
            else:
                out[p.name] = ""
        # বাড়তি provided parameter-ও পাস করা যায় (placeholder ব্যবহারের জন্য)
        for k, v in provided.items():
            out.setdefault(k, v)
        return out


def load_recipe(text: str) -> Recipe:
    """YAML বা JSON text থেকে Recipe।"""
    stripped = text.strip()
    if stripped.startswith("{"):
        return Recipe.from_dict(json.loads(stripped))
    try:
        import yaml  # type: ignore
    except ImportError:
        raise RecipeError("YAML পড়তে PyYAML লাগবে, অথবা JSON recipe দিন") from None
    data = yaml.safe_load(stripped)
    if not isinstance(data, dict):
        raise RecipeError("recipe document একটি mapping হতে হবে")
    return Recipe.from_dict(data)


@dataclass
class RecipeRunRecord:
    title: str
    step_results: list[dict] = field(default_factory=list)
    completed: bool = False


class RecipeRunner:
    """handlers: tool নাম -> callable(arguments: dict) -> result"""

    def __init__(self, handlers: dict[str, Callable[[dict], object]]):
        self.handlers = handlers

    @staticmethod
    def _fill(value, params: dict[str, str]):
        if isinstance(value, str):
            out = value
            for k, v in params.items():
                out = out.replace("{" + k + "}", v)
            return out
        if isinstance(value, dict):
            return {k: RecipeRunner._fill(v, params) for k, v in value.items()}
        if isinstance(value, list):
            return [RecipeRunner._fill(v, params) for v in value]
        return value

    def run(self, recipe: Recipe, provided: dict[str, str] | None = None) -> RecipeRunRecord:
        params = recipe.resolve_parameters(provided or {})
        record = RecipeRunRecord(title=recipe.title)
        for i, step in enumerate(recipe.steps):
            handler = self.handlers.get(step.tool)
            if handler is None:
                raise RecipeError(f"step {i}-{step.tool}: handler register করা নেই")
            args = self._fill(step.arguments, params)
            result = handler(args)  # exception propagate হয় — silent continue নয়
            record.step_results.append({"step": i, "tool": step.tool, "arguments": args, "result": result})
        record.completed = True
        return record

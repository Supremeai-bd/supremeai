"""gateway/service/tool_schema_gate.py — bounded tool-argument schema gate.

বাংলা (issue #7 ledger → audit digest P0 #251 "Strict Tool/MCP Schema Gate"):
``chat_tool_loop``-এর allowlisted সার্ভার-টুলগুলোর JSON-Schema-স্টাইল
``parameters`` এতদিন শুধু OpenAI-কে দেখানো হতো — সার্ভার সাইডে যাচাই ছিল
শুধু "JSON parse + dict" মাত্র; টাইপ, বাউন্ড, অজানা key বা আকার হ্যান্ডলারের
ভিতরে (বা ``TypeError``-এ) গিয়ে ধরা পড়ত। এই মডিউল সেই গ্যাপ বন্ধ করে:
stdlib-only, bounded (depth/size budget) draft-07-subset ভ্যালিডেটর যা
``execute_tool_call``-এর আগে fail-closed গেট দেয়।

Design contracts:
- **Fail-closed**: অবৈধ/অতিরিক্ত বড় args কখনো handler-এ পৌঁছায় না।
- **Bounded**: স্কিমা গভীরতা, আর্গুমেন্ট বাইট-বাজেট, স্ট্রিং দৈর্ঘ্য ও
  array আইটেম সংখ্যায় কঠোর সীমা — কোনো unbounded traversal নেই।
- **Honest errors**: প্রতিটি প্রত্যাখ্যানে মডেল ঠিক কী ঠিক করবে সেটা বোঝায়
  (existing ``invalid tool arguments`` ভাষার সাথে সামঞ্জস্য)।
- এটি MCP পে-লোডের জন্যও একই গেট — একই ফাংশন, কোনো নতুন dependency নেই।
"""
from __future__ import annotations

import json
from typing import Any

#: আর্গুমেন্ট-অবজেক্টের সর্বোচ্চ serialized আকার (bytes) — বিশাল payload
#: json.dumps-ও দুর্বল করে দেয়, তাই প্রথমেই বাজেট।
MAX_ARG_BYTES = 16_000
#: একটি string argument-এর সর্বোচ্চ দৈর্ঘ্য (handler-রা নিজেরাও truncate করে,
#: কিন্তু গেটে আটকানো ব্যয়বহুল কাজ এড়ায়)।
MAX_STRING_CHARS = 4_000
#: array argument-এর সর্বোচ্চ আইটেম।
MAX_ARRAY_ITEMS = 32
#: স্কিমা/মান traversal-এর সর্বোচ্চ গভীরতা (object-in-object)।
MAX_SCHEMA_DEPTH = 4
#: একটি object argument-এ সর্বোচ্চ কতগুলো property গ্রহণযোগ্য।
MAX_PROPERTIES = 16

_ALLOWED_TYPES = {"string", "integer", "number", "boolean", "array", "object"}


def _type_name(value: Any) -> str:
    if isinstance(value, bool):  # bool আগে — bool ও int-এর subclass
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "null"


def _check_bounds(name: str, schema: dict[str, Any], value: float) -> str | None:
    """draft-07 সংখ্যা-বাউন্ড (minimum/maximum) — integer ও number উভয়ের জন্য।"""
    minimum = schema.get("minimum")
    if isinstance(minimum, (int, float)) and value < minimum:
        return f"'{name}' must be >= {minimum}"
    maximum = schema.get("maximum")
    if isinstance(maximum, (int, float)) and value > maximum:
        return f"'{name}' must be <= {maximum}"
    return None


def _join(parent: str, key: str) -> str:
    """নেস্টেড পাথ নাম — টপ-লেভেলে অতিরিক্ত প্রিফিক্স নেই (সৎ, পড়ার মতো error)।"""
    return key if not parent else f"{parent}.{key}"


def _validate_value(name: str, schema: dict[str, Any], value: Any, depth: int) -> str | None:
    """একটি declared property-র মান যাচাই — bounded, fail-closed।"""
    if depth > MAX_SCHEMA_DEPTH:
        return f"'{name}' exceeds the maximum nesting depth of {MAX_SCHEMA_DEPTH}"
    declared = schema.get("type")
    if declared not in _ALLOWED_TYPES:
        return f"'{name}' has an unsupported schema type: {declared!r}"
    actual = _type_name(value)
    if declared == "number":
        if actual not in {"integer", "number"}:
            return f"'{name}' must be a number"
        return _check_bounds(name, schema, float(value))
    if declared == "integer":
        if actual != "integer":
            return f"'{name}' must be an integer"
        return _check_bounds(name, schema, int(value))
    if declared != actual:
        return f"'{name}' must be of type {declared}"
    if declared == "boolean":
        # বাংলা মন্তব্য (#3223 / upstream UB-109): বৈধ boolean-এর কোনো দৈর্ঘ্য/সীমা-চেক নেই —
        # আগে নিচের object-শাখার len(value) চলে টাইপ-ম্যাচ করা বৈধ বুলিয়ানে
        # `TypeError: object of type 'bool' has no len()` করত (প্রতিটি বৈধ টুল-কলে)।
        return None
    if declared == "string":
        if len(value) > MAX_STRING_CHARS:
            return f"'{name}' exceeds the maximum length of {MAX_STRING_CHARS} characters"
        return None
    if declared == "array":
        if len(value) > MAX_ARRAY_ITEMS:
            return f"'{name}' exceeds the maximum of {MAX_ARRAY_ITEMS} items"
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value[: MAX_ARRAY_ITEMS + 1]):
                error = _validate_value(f"{name}[{index}]", item_schema, item, depth + 1)
                if error is not None:
                    return error
        return None
    # declared == "object"
    if len(value) > MAX_PROPERTIES:
        return f"'{name}' exceeds the maximum of {MAX_PROPERTIES} properties"
    properties = schema.get("properties")
    if isinstance(properties, dict):
        return _validate_object(name, schema, value, depth)
    return None


def _validate_object(name: str, schema: dict[str, Any], value: dict[str, Any], depth: int) -> str | None:
    """declared ``properties``-সহ object — অজানা key প্রত্যাখ্যান (allowlist নীতি)।"""
    properties = schema.get("properties") or {}
    for key, sub_schema in properties.items():
        if key in value:
            error = _validate_value(_join(name, key), sub_schema, value[key], depth + 1)
            if error is not None:
                return error
    extra = sorted(set(value) - set(properties))
    if extra:
        return f"unexpected argument '{extra[0]}' for '{name or 'tool'}'"
    return None


def validate_tool_arguments(
    parameters: dict[str, Any] | None, args: dict[str, Any]
) -> str | None:
    """টুল আর্গুমেন্ট তার ঘোষিত ``parameters`` স্কিমার সাথে মিলাও।

    Returns:
        ``None`` ভ্যালিড হলে; নইলে মডেল-পাঠযোগ্য এক লাইনের সৎ কারণ
        (caller এটি ``invalid tool arguments: …`` এর সাথে জোড়া দেয়)।
    """
    if not isinstance(parameters, dict):
        # স্কিমা-বিহীন স্পেক = গেট দিয়ে যেতে পারে না (fail-closed)।
        return "tool has no declared parameter schema"
    if not isinstance(args, dict):
        return "must be a JSON object"
    try:
        serialized = json.dumps(args, ensure_ascii=False)
    except (TypeError, ValueError):
        return "arguments are not JSON-serializable"
    if len(serialized.encode("utf-8")) > MAX_ARG_BYTES:
        return f"arguments exceed the maximum payload of {MAX_ARG_BYTES} bytes"

    if parameters.get("type") not in (None, "object"):
        return "tool parameter schema must declare type 'object'"
    declared_required = parameters.get("required")
    if isinstance(declared_required, list):
        missing = [key for key in declared_required if key not in args]
        if missing:
            return f"missing required argument '{missing[0]}'"
    return _validate_object("", parameters, args, depth=1)

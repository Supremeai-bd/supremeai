"""core.services.contacts — Stateful-actions T1 (plan: docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md).

বাংলা: `@Phone আম্মুকে কল দাও`-জাতীয় অনুরোধের প্রথম ধাপ — **ব্যক্তি-শনাক্তকরণ**।
তিনটি deterministic স্তর (LLM এখানে নেই):

1. ``alias_graph``  — সম্পর্ক-প্রতিশব্দ গ্রাফ (mom ↔ আম্মু/মা/amu) + নাম-নরমালাইজ
2. ``resolver``     — কন্টাক্ট-মিল ও deterministic disambiguation gate (T2-seed)
3. ``store``        — JSON-file কন্টাক্ট স্টোর (env-path, owner-scoped)

``mentions`` — ``@Phone/@Mail/@Inbox`` mention নিষ্কাশন (routing hint)।
নির্বাহ-পৃষ্ঠ: ``contacts_resolve`` governed tool (R1) — ``core.agent_tool_specs``।
"""

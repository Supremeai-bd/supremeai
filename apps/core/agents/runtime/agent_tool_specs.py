"""core.agent_tool_specs — OpenAI-style declarations for the governed tool registry.

বাংলা: চ্যাট কী কী টুল *দেখতে* পায় তার একক ঘোষণা (declaration), নির্বাহ নয়।
প্রকৃত নির্বাহ ``core.tool_loop``-এ থাকে — এই ফাইলটা কেবল নাম, বর্ণনা ও
প্যারামিটার-স্কিমা ধরে, যাতে মডেল OpenAI ``tools`` আকৃতিতে কল করতে পারে।

কেন আলাদা টেবিল (docstring থেকে স্কিমা তৈরি নয়): ফাংশন-সিগনেচার থেকে
অটো-স্কিমা তৈরি করলে ডিফল্ট/অপশনাল পার্থক্য নীরবে বদলে যেতে পারে, আর
``**kwargs``-জাতীয় টুল ভুল স্কিমা দিত। এখানে হাতে-লেখা স্কিমা, আর
``tests/test_agent_tool_surface.py`` রেজিস্ট্রির সাথে হুবহু মিলিয়ে দেখে
(নতুন গভর্নড টুল যোগ হলে spec ছাড়া CI ফেল করবে)।

গুরুত্বপূর্ণ সীমা: ব্রাউজার-অটোমেশনের রিড টুলগুলো (open, inspect, screenshot) R0 হিসেবে
সরাসরি অনুমোদিত, তবে স্টেট-পরিবর্তনকারী টুলগুলো (click, fill) R2 হিসেবে মানব-অনুমোদন
(HITL TaskApprovalCard) সাপেক্ষ।
"""

from __future__ import annotations

from typing import Any

#: OpenAI ``tools`` entries for every governed tool that can *ever* run from chat.
#: ``policy_name`` must match a key in ``core.mcp_policy.TOOL_PROVIDER_ACTION``.
TOOL_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "search_database",
        "description": (
            "Search the workspace database (tasks, messages, projects) with a "
            "case-insensitive text query. Read-only."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Text to look for. Keep it short (a few words).",
                    "minLength": 1,
                    "maxLength": 200,
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "check_system_health",
        "description": "Read current system health status (service availability). Read-only.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "cot_verify_math",
        "description": (
            "Verify a claimed mathematical result symbolically (deterministic, "
            "no side effects). Use before quoting any computed number."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "description": "The expression to evaluate, e.g. '2**0.5'.",
                    "minLength": 1,
                    "maxLength": 500,
                },
                "claimed_result": {
                    "type": "string",
                    "description": "The result being checked, as text.",
                    "minLength": 1,
                    "maxLength": 200,
                },
            },
            "required": ["expression", "claimed_result"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sandbox_execute",
        "description": (
            "Run Python in the R1 confined sandbox lane (LocalSandboxRunner, "
            "workspace-write tier): env scrubbed (no secrets visible to guest "
            "code), cwd jailed to the sandbox root, timeout + output capped. "
            "Use this to execute and self-test code you generate. For "
            "production-grade execution use execute_python_code (R5, approval "
            "required, unavailable in chat). Honest limit: process-local "
            "confinement, not OS-level network isolation."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Python source to execute in the sandbox lane.",
                    "minLength": 1,
                    "maxLength": 20_000,
                },
                "timeout_s": {
                    "type": "number",
                    "description": "Timeout in seconds (default 30, clamped to 1–60).",
                    "minimum": 1,
                    "maximum": 60,
                },
            },
            "required": ["code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "execute_python_code",
        "description": (
            "Run sandboxed Python. Declared for completeness only: policy rates it "
            "R5 (critical), so it never executes without human approval, and chat "
            "has no approval hook yet — the manifest reports it as unavailable. "
            "For autonomous code execution use sandbox_execute (R1 lane)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Python source to execute.",
                    "minLength": 1,
                    "maxLength": 20_000,
                }
            },
            "required": ["code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "browser_open",
        "description": "Open a web page in the autonomous executive browser session. Read-only (R0).",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The URL to open in the browser.",
                    "minLength": 1,
                    "maxLength": 2048,
                }
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "browser_inspect",
        "description": "Inspect text content or specific element on the current browser page. Read-only (R0).",
        "parameters": {
            "type": "object",
            "properties": {
                "selector": {
                    "type": "string",
                    "description": "Optional CSS selector to inspect specific element text.",
                    "maxLength": 500,
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "browser_screenshot",
        "description": "Capture a screenshot of the current browser page. Read-only (R0).",
        "parameters": {
            "type": "object",
            "properties": {
                "full_page": {
                    "type": "boolean",
                    "description": "Whether to capture the entire scrollable page height.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "browser_verify_result",
        "description": (
            "Verify post-condition proof (URL substring or visible CSS selector) "
            "on the active browser page before claiming task completion. Read-only (R0)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "expected_selector_or_url": {
                    "type": "string",
                    "description": "Expected URL substring or CSS selector that proves the step succeeded.",
                    "minLength": 1,
                    "maxLength": 500,
                }
            },
            "required": ["expected_selector_or_url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "browser_click",
        "description": "Click an element matching CSS selector on the current page. State-changing (R2) — requires human approval.",
        "parameters": {
            "type": "object",
            "properties": {
                "selector": {
                    "type": "string",
                    "description": "CSS selector of the button/link/element to click.",
                    "minLength": 1,
                    "maxLength": 500,
                }
            },
            "required": ["selector"],
            "additionalProperties": False,
        },
    },
    {
        "name": "browser_fill",
        "description": "Fill a form input field matching CSS selector on the current page. State-changing (R2) — requires human approval.",
        "parameters": {
            "type": "object",
            "properties": {
                "selector": {
                    "type": "string",
                    "description": "CSS selector of the input field to fill.",
                    "minLength": 1,
                    "maxLength": 500,
                },
                "value": {
                    "type": "string",
                    "description": "Text value to enter into the field.",
                    "maxLength": 10000,
                },
            },
            "required": ["selector", "value"],
            "additionalProperties": False,
        },
    },
    {
        "name": "contacts_resolve",
        "description": (
            "Resolve a person reference (name or relationship alias like 'mom'/'আম্মু') against the saved contacts store. Read-only. Returns candidate contacts with endpoints and whether a disambiguation choice is needed."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Person to find: a saved name or a relationship word (mom, baba, আম্মু...).",
                    "minLength": 1,
                    "maxLength": 120,
                },
                "kind": {
                    "type": "string",
                    "enum": ["any", "phone", "mail", "telegram"],
                    "description": "Endpoint type to resolve for. Default any."
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },

    {
        "name": "contacts_send",
        "description": (
            "Prepare a call/WhatsApp/email to a person (name or relationship alias). ALWAYS requires human approval: returns a preview to confirm, or recipient choices when ambiguous. The backend never sends by itself — approval produces the device deep-link."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Person to contact: a saved name or a relationship word (mom, baba, আম্মু...).",
                    "minLength": 1,
                    "maxLength": 120,
                },
                "kind": {
                    "type": "string",
                    "enum": ["call", "whatsapp", "mail"],
                    "description": "What to do: phone call, WhatsApp message, or email."
                },
                "message": {
                    "type": "string",
                    "description": "Message text for whatsapp/mail. Ignored for call.",
                    "maxLength": 1000,
                },
            },
            "required": ["query", "kind"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mcp_tower_catalog",
        "description": (
            "Searchable index of the MCP Control Tower tools this caller may call "
            "(read-only). Use it to discover relevant Tower capabilities (github, "
            "supabase, render, redis, cloudflare, ai, memory, docs, graphify, "
            "devtools, bridge, guardian...) instead of assuming a tool exists. Pair "
            "with mcp_tower_describe then mcp_tower_invoke."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text search across tool names/descriptions.", "maxLength": 200},
                "category": {
                    "type": "string",
                    "description": "Optional category filter (e.g. 'github', 'supabase', 'render', 'ai').",
                    "maxLength": 60,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mcp_tower_describe",
        "description": (
            "Return the exact parameter contract and risk level of ONE MCP Control "
            "Tower tool (read-only). Call this before mcp_tower_invoke so you send "
            "the correct arguments. Never call it on the meta-tools themselves."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tool": {
                    "type": "string",
                    "description": "The Tower tool name to inspect (e.g. 'github.read_file').",
                    "minLength": 1,
                    "maxLength": 80,
                }
            },
            "required": ["tool"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mcp_tower_invoke",
        "description": (
            "Invoke ONE MCP Control Tower tool through the governed agent bridge. "
            "Non-destructive Tower tools run autonomously; destructive tools are "
            "refused by the bridge (fail-closed) and require an admin/human approval "
            "path. Always call mcp_tower_describe first to learn the exact arguments. "
            "Never pass confirm:true — the bridge strips it."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tool": {
                    "type": "string",
                    "description": "The Tower tool name to invoke (e.g. 'github.read_file', 'supabase_read_table').",
                    "minLength": 1,
                    "maxLength": 80,
                },
                "arguments": {
                    "type": "object",
                    "description": "The target tool's arguments object (see mcp_tower_describe).",
                    "additionalProperties": True,
                },
                "confirm": {
                    "type": "boolean",
                    "description": "MUST stay false — the bridge never forwards confirmation for destructive actions.",
                    "default": False,
                },
            },
            "required": ["tool"],
            "additionalProperties": False,
        },
    },
    {
        "name": "supabase_query",
        "description": (
            "Read rows from a Supabase Postgres table via the REST (PostgREST) API. "
            "Read-only and injection-safe: builds a SELECT/equality-filtered GET, never "
            "raw SQL. Use for analytics or lookups the agent needs (e.g. list tasks, "
            "count records, read a user's projects)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "table": {
                    "type": "string",
                    "description": "Table name (single identifier, e.g. 'tasks', 'projects').",
                    "minLength": 1,
                    "maxLength": 80,
                },
                "columns": {
                    "type": "string",
                    "description": "Comma-separated columns to select. Defaults to '*'.",
                    "default": "*",
                },
                "filters": {
                    "type": "object",
                    "description": "Equality filters as {column: value}; value may include a PostgREST operator like 'eq.open' or 'gte.10'.",
                    "additionalProperties": True,
                },
                "limit": {"type": "integer", "description": "Max rows to return (1-1000).", "default": 20},
                "order": {"type": "string", "description": "Optional order clause, e.g. 'created_at.desc'.", "default": ""},
            },
            "required": ["table"],
            "additionalProperties": False,
        },
    },
    {
        "name": "web_fetch",
        "description": (
            "Fetch a web page's text content for read-only research (no browser session "
            "needed). Use when you need live web information but don't need to render JS."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The http(s) URL to fetch.",
                    "minLength": 1,
                    "maxLength": 2048,
                },
                "max_chars": {"type": "integer", "description": "Truncate the returned text to this many chars.", "default": 8000},
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "file_read",
        "description": (
            "Read a file inside the workspace (read-only, path-guarded). Refuses paths "
            "outside the workspace root or matching secret patterns (.env, credentials, id_rsa...)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Workspace-relative file path to read.",
                    "minLength": 1,
                    "maxLength": 512,
                }
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "file_write",
        "description": (
            "Write a file inside the workspace (path-guarded; refuses secrets and path "
            "escape). Use for creating/updating code, notes, or generated artifacts the "
            "agent produces. Destructive overwrites are allowed only within the workspace."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Workspace-relative file path to write.",
                    "minLength": 1,
                    "maxLength": 512,
                },
                "content": {
                    "type": "string",
                    "description": "Full file content to write.",
                    "minLength": 1,
                },
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_store",
        "description": (
            "Persist a memory entry (fact/note/instruction) to the agent's local knowledge "
            "store for later recall. Use to remember user preferences, decisions, or reusable patterns."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "The memory content to store.", "minLength": 1},
                "kind": {
                    "type": "string",
                    "description": "Memory kind.",
                    "enum": ["fact", "note", "instruction", "preference"],
                    "default": "fact",
                },
                "tags": {"type": "string", "description": "Comma-separated tags for later filtering.", "default": ""},
            },
            "required": ["content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_recall",
        "description": (
            "Recall stored memories, optionally filtered by a substring query. Read-only."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional substring filter across content + tags.", "default": ""},
                "limit": {"type": "integer", "description": "Max entries to return.", "default": 10},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "task_create",
        "description": (
            "Create a tracked task (status 'open') for the agent's own planning and "
            "progress tracking. Returns the new task id."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short task title.", "minLength": 1, "maxLength": 200},
                "description": {"type": "string", "description": "Longer description / acceptance criteria.", "default": ""},
                "priority": {
                    "type": "string",
                    "description": "Priority level.",
                    "enum": ["low", "normal", "high", "critical"],
                    "default": "normal",
                },
            },
            "required": ["title"],
            "additionalProperties": False,
        },
    },
    {
        "name": "task_update",
        "description": (
            "Update a task's status and/or append a progress note. Use to mark work done "
            "or record blockers."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "The task id returned by task_create.", "minLength": 1},
                "status": {
                    "type": "string",
                    "description": "New status (e.g. 'in_progress', 'done', 'blocked'). Leave empty to keep current.",
                    "default": "",
                },
                "note": {"type": "string", "description": "Optional progress note to append.", "default": ""},
            },
            "required": ["task_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "approval_request",
        "description": (
            "Record a PENDING human-approval request for an action the agent wants to take "
            "but that needs a human sign-off (the HITL hook for R2-R5 tools). Records the "
            "request and returns a card; NO side effect is taken until a human approves."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "What needs approval.", "minLength": 1, "maxLength": 200},
                "detail": {"type": "string", "description": "Why it is needed / what will happen on approval.", "default": ""},
                "risk": {
                    "type": "string",
                    "description": "Risk level of the pending action (R2-R6).",
                    "enum": ["R2", "R3", "R4", "R5", "R6"],
                    "default": "R2",
                },
            },
            "required": ["title"],
            "additionalProperties": False,
        },
    },
)

#: Fast lookup: tool name -> spec.
SPECS_BY_NAME: dict[str, dict[str, Any]] = {spec["name"]: spec for spec in TOOL_SPECS}


def openai_tool_entry(name: str) -> dict[str, Any] | None:
    """Return ``{"type": "function", "function": {...}}`` for one tool, or ``None``."""
    spec = SPECS_BY_NAME.get(name)
    if spec is None:
        return None
    return {
        "type": "function",
        "function": {
            "name": spec["name"],
            "description": spec["description"],
            "parameters": spec["parameters"],
        },
    }

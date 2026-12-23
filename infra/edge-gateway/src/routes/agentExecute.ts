import {
  PagesContext,
  fetchWithTimeout,
  handleCorsPreflight,
  isRestrictedEdgeHost,
  jsonEdgeResponse,
  resolveUpstreamOrigin,
  safeEdgeFetch,
  verifyUpstreamSession,
} from '../lib/edgeRuntime';
import {
  AGENT_COMPLETION_HONESTY_RULE,
  AGENT_MCP_TRUST_RULE,
  AGENT_TOOL_LIMITS,
  AGENT_UNTRUSTED_CONTENT_RULE,
  wrapUntrustedWebContent,
} from '../lib/agentToolContracts';
import { isTrustedMcpHost, parseTrustedMcpHosts, isAllowedMcpPort } from '../lib/mcpHostPolicy';
import { checkAgentExecutionRateLimit, type RateLimitKvLike } from '../lib/agentRateLimit';
import { aggregateCapabilityStatus, makeCapabilityReceipt } from '../lib/agentCapabilityReceipts';
import { isProtectedWorkspaceFile } from '../lib/edgeRuntime';
import {
  executeEditWorkspaceFileTool,
  executeGenerateImageTool,
  executeInvokeMcpTool,
  executeSaveUserMemoryTool,
  executeSearchWorkspaceTool,
} from '../lib/agentLocalTools';
import { extractHtmlTitle, extractReadablePageSnippet } from '../lib/scheduleExecution';
import type { AgentExecuteResponse, AgentToolAction } from '../lib/sharedTypes';
import type {
  AgentCapabilityReceipt,
  AgentExecutionStep,
  GroundingSource,
} from '../lib/sharedTypes';

interface WorkspaceFileInput {
  path: string;
  lang?: string;
  content: string;
}

const VALID_DASHBOARD_ACTIONS = new Set([
  'toggle_dark_mode',
  'toggle_light_mode',
  'open_usage',
  'open_settings',
  'open_knowledge',
  'open_history',
  'open_admin_health',
  'open_admin_ai',
  'open_admin_security',
  'open_admin_releases',
  'toggle_voice',
]);

const EDGE_FUNCTION_DECLARATIONS = [
  {
    name: 'list_workspace_files',
    description:
      'List files currently open in the user active workspace project buffer.',
    parameters: {
      type: 'OBJECT',
      properties: {
        dir: { type: 'STRING', description: 'Optional directory filter prefix.' },
      },
    },
  },
  {
    name: 'read_workspace_file',
    description: 'Read a file from the user active virtual workspace project buffer.',
    parameters: {
      type: 'OBJECT',
      properties: {
        path: { type: 'STRING', description: 'Relative path inside workspace.' },
      },
      required: ['path'],
    },
  },
  {
    name: 'search_workspace',
    description:
      'Search across all active virtual workspace files for a code symbol, string, or pattern.',
    parameters: {
      type: 'OBJECT',
      properties: {
        query: { type: 'STRING', description: 'Substring or symbol to find.' },
        pathPrefix: { type: 'STRING', description: 'Optional directory filter prefix.' },
      },
      required: ['query'],
    },
  },
  {
    name: 'edit_workspace_file',
    description:
      'Apply a surgical search-and-replace patch to an existing file in the active virtual workspace buffer.',
    parameters: {
      type: 'OBJECT',
      properties: {
        path: { type: 'STRING', description: 'Relative path of the file to patch.' },
        oldText: { type: 'STRING', description: 'Exact existing snippet to replace.' },
        newText: { type: 'STRING', description: 'Replacement snippet.' },
      },
      required: ['path', 'oldText', 'newText'],
    },
  },
  {
    name: 'web_browse',
    description: 'Fetch a public http/https webpage and extract title and text content.',
    parameters: {
      type: 'OBJECT',
      properties: {
        url: { type: 'STRING', description: 'Public https:// or http:// URL to fetch.' },
      },
      required: ['url'],
    },
  },
  {
    name: 'open_virtual_browser',
    description: 'Open a target URL in the user Virtual Browser tab.',
    parameters: {
      type: 'OBJECT',
      properties: {
        url: { type: 'STRING', description: 'Full URL to open.' },
      },
      required: ['url'],
    },
  },
  {
    name: 'create_scheduled_task',
    description: 'Prepare a recurring scheduled web monitoring job for user approval.',
    parameters: {
      type: 'OBJECT',
      properties: {
        title: { type: 'STRING' },
        targetUrl: { type: 'STRING' },
        cadence: { type: 'STRING' },
        cronExpression: { type: 'STRING' },
        instruction: { type: 'STRING' },
      },
      required: ['title', 'targetUrl', 'cadence', 'cronExpression', 'instruction'],
    },
  },
  {
    name: 'update_workspace_project',
    description: 'Write or update runnable files inside the user Workspace editor.',
    parameters: {
      type: 'OBJECT',
      properties: {
        title: { type: 'STRING' },
        runtime: { type: 'STRING' },
        entryFile: { type: 'STRING' },
        files: {
          type: 'ARRAY',
          items: {
            type: 'OBJECT',
            properties: {
              path: { type: 'STRING' },
              lang: { type: 'STRING' },
              content: { type: 'STRING' },
            },
            required: ['path', 'lang', 'content'],
          },
        },
      },
      required: ['files'],
    },
  },
  {
    name: 'run_dashboard_action',
    description: 'Trigger a safe dashboard navigation or UI control action.',
    parameters: {
      type: 'OBJECT',
      properties: {
        action: { type: 'STRING' },
      },
      required: ['action'],
    },
  },
  {
    name: 'generate_image',
    description:
      'Generate an inline vector visual illustration or poster card for the user prompt.',
    parameters: {
      type: 'OBJECT',
      properties: {
        prompt: { type: 'STRING', description: 'Detailed visual description.' },
        aspectRatio: {
          type: 'STRING',
          description: 'One of: 1:1, 16:9, 9:16.',
        },
      },
      required: ['prompt'],
    },
  },
  {
    name: 'save_user_memory',
    description:
      'Save an explicit durable user preference, stack choice, or fact to cross-session AI Memory.',
    parameters: {
      type: 'OBJECT',
      properties: {
        content: { type: 'STRING', description: 'Concise factual statement to remember.' },
        kind: { type: 'STRING', description: 'One of: fact, preference, decision, task.' },
      },
      required: ['content'],
    },
  },
  {
    name: 'invoke_mcp_tool',
    description:
      'Call a tool on the user Personal MCP Gateway (*.mcp.supremeai.ai) or another registered/trusted MCP host (SUPREMEAI_TRUSTED_MCP_HOSTS). Unregistered public endpoints are rejected.',
    parameters: {
      type: 'OBJECT',
      properties: {
        serverUrl: {
          type: 'STRING',
          description: 'Registered/trusted MCP endpoint URL (e.g. https://*.mcp.supremeai.ai).',
        },
        toolName: { type: 'STRING', description: 'Exact MCP tool name.' },
        argumentsJson: { type: 'STRING', description: 'JSON object string of tool arguments.' },
        readOnly: {
          type: 'BOOLEAN',
          description: 'True only for non-mutating read queries; false stages user approval.',
        },
      },
      required: ['serverUrl', 'toolName'],
    },
  },
];

interface GeminiRestPart {
  text?: string;
  functionCall?: {
    id?: string;
    name?: string;
    args?: Record<string, unknown>;
  };
  functionResponse?: {
    id?: string;
    name: string;
    response: Record<string, unknown>;
  };
}

import { Hono } from 'hono';
import type { ApiDeps, ApiEnv } from '../types';

export async function handleAgentExecuteRequest(context: PagesContext, fetchImpl: typeof fetch = fetch): Promise<Response> {
  const { request, env } = context;
  if (request.method === 'OPTIONS') return handleCorsPreflight(request, env);
  if (request.method !== 'POST') {
    return jsonEdgeResponse({ error: 'Method not allowed' }, 405, request, undefined, env);
  }

  // বাংলা মন্তব্য: এজ রানটাইমে অটোনোমাস এজেন্ট টুল-লুপ চালানোর আগে বৈধ সেশন যাচাই করা হচ্ছে
  const session = await verifyUpstreamSession(request, resolveUpstreamOrigin(env));
  if (!session.valid || session.isGuest) {
    return jsonEdgeResponse(
      { error: 'Authentication is required for autonomous agent execution.' },
      401,
      request,
      undefined,
      env
    );
  }

  const body = (await request.json().catch(() => ({}))) as {
    prompt?: unknown;
    language?: unknown;
    workspaceFiles?: unknown;
    recentTurns?: unknown;
    approvedActionIds?: unknown;
  };

  const rawPrompt = typeof body.prompt === 'string' ? body.prompt.trim() : '';
  if (!rawPrompt) {
    return jsonEdgeResponse({ error: 'prompt is required.' }, 400, request, undefined, env);
  }

  // বাংলা মন্তব্য (#2164): চুক্তির কনস্ট্যান্ট (agentToolContracts.ts / studio-runtime-spec.json)
  // এখন server-side-এ বাধ্যতামূলক। অতিরিক্ত ইনপুট আগে চুপচাপ কেটে ফেলা হতো (`.slice(0, 20)`,
  // `.slice(-4)`) — এখন স্পষ্ট 413 দেওয়া হয়, যাতে ক্লায়েন্ট চুক্তির বাইরে গেলে তা দৃশ্যমান হয়।
  if (rawPrompt.length > AGENT_TOOL_LIMITS.MAX_PROMPT_CHARS) {
    return jsonEdgeResponse(
      { error: `prompt exceeds the ${AGENT_TOOL_LIMITS.MAX_PROMPT_CHARS}-character limit.` },
      413,
      request,
      undefined,
      env
    );
  }

  const rawWorkspaceFiles = Array.isArray(body.workspaceFiles) ? body.workspaceFiles : [];
  if (rawWorkspaceFiles.length > AGENT_TOOL_LIMITS.MAX_WORKSPACE_FILES) {
    return jsonEdgeResponse(
      { error: `workspaceFiles exceeds the ${AGENT_TOOL_LIMITS.MAX_WORKSPACE_FILES}-file limit.` },
      413,
      request,
      undefined,
      env
    );
  }
  const virtualFiles: WorkspaceFileInput[] = rawWorkspaceFiles.filter(
    (f): f is WorkspaceFileInput =>
      Boolean(f) &&
      typeof (f as WorkspaceFileInput).path === 'string' &&
      typeof (f as WorkspaceFileInput).content === 'string'
  );
  const oversizedFile = virtualFiles.find(
    (f) => f.content.length > AGENT_TOOL_LIMITS.MAX_WORKSPACE_FILE_CHARS
  );
  if (oversizedFile) {
    return jsonEdgeResponse(
      {
        error: `workspace file "${oversizedFile.path}" exceeds the ${AGENT_TOOL_LIMITS.MAX_WORKSPACE_FILE_CHARS}-character limit.`,
      },
      413,
      request,
      undefined,
      env
    );
  }

  const rawRecentTurns = Array.isArray(body.recentTurns) ? body.recentTurns : [];
  if (rawRecentTurns.length > AGENT_TOOL_LIMITS.MAX_RECENT_TURNS) {
    return jsonEdgeResponse(
      { error: `recentTurns exceeds the ${AGENT_TOOL_LIMITS.MAX_RECENT_TURNS}-turn limit.` },
      413,
      request,
      undefined,
      env
    );
  }
  const recentContext = rawRecentTurns
    .map(
      (t: { role?: unknown; content?: unknown }) =>
        `${String(t?.role || 'user')}: ${String(t?.content || '').slice(0, AGENT_TOOL_LIMITS.MAX_RECENT_TURN_CHARS)}`
    )
    .join('\n');
  const languageHint = typeof body.language === 'string' ? body.language : 'en';

  const geminiKey = env?.GEMINI_API_KEY?.trim();
  if (!geminiKey || geminiKey === 'MY_GEMINI_API_KEY') {
    return jsonEdgeResponse(
      { status: 'fallback_chat', reason: 'no_gemini_key' } satisfies AgentExecuteResponse,
      200,
      request,
      undefined,
      env
    );
  }

  // বাংলা মন্তব্য (#2164): per-identity rate limit (চুক্তি: AGENT_EXECUTIONS_PER_5MIN = ১০)।
  // পরিচয় = JWT-যাচাইকৃত user_id, না থাকলে email; দুটোই না থাকলে 'unknown' বাকেট।
  // শুধু সত্যিকারের এক্সিকিউশন বাজেট খরচ করে — 401/413 ও no_gemini_key fallback নয়।
  // #2700 N5: SUPREMEAI_KV binding দিয়ে cross-isolate কাউন্ট (লোকাল Map = L1 fallback)।
  const rateLimitKv = (env as Record<string, unknown> | undefined)?.SUPREMEAI_KV as
    | RateLimitKvLike
    | undefined;
  const rateDecision = await checkAgentExecutionRateLimit(
    session.user_id || session.email || 'unknown',
    Date.now(),
    rateLimitKv
  );
  if (!rateDecision.allowed) {
    return jsonEdgeResponse(
      {
        error: `Rate limit exceeded: at most ${rateDecision.limit} agent executions per ${
          rateDecision.windowMs / 60000
        } minutes per identity.`,
      },
      429,
      request,
      { 'Retry-After': String(rateDecision.retryAfterSeconds) },
      env
    );
  }

  const contents: Array<{ role: string; parts: GeminiRestPart[] }> = [
    {
      role: 'user',
      parts: [
        {
          text: [
            recentContext ? `Recent Conversation:\n${recentContext}` : '',
            virtualFiles.length > 0
              ? `Active Virtual Workspace Files: ${virtualFiles.map((f) => f.path).join(', ')}`
              : '',
            `Preferred Language: ${languageHint}`,
            `User Task Request:\n${rawPrompt}`,
          ]
            .filter(Boolean)
            .join('\n\n'),
        },
      ],
    },
  ];

  const steps: AgentExecutionStep[] = [];
  const actions: AgentToolAction[] = [];
  const groundingSources: GroundingSource[] = [];
  // বাংলা মন্তব্য (#2165): প্রতিটি টুল-কল/অ্যাকশনের সত্য-রসিদ; লুপের আগেই অনুমোদিত id জানা দরকার।
  const receipts: AgentCapabilityReceipt[] = [];
  const approvedIds = new Set<string>(
    Array.isArray(body.approvedActionIds) ? body.approvedActionIds.map((id) => String(id)) : []
  );
  let finalAnswer = '';

  const runTool = async (
    name: string,
    args: Record<string, unknown>,
    stepIndex: number
  ): Promise<Record<string, unknown>> => {
    const started = Date.now();
    const stepId = `edge_step_${stepIndex}`;
    // বাংলা মন্তব্য (#2165): এজ-এক্সিকিউশনের রসিদ। ক্লায়েন্ট অ্যাকশন তৈরি হলে রসিদ
    // লুপের শেষে অ্যাকশনের জন্য তৈরি হয় (executor: 'client') — এখানে নয়।
    const recordEdge = (status: 'completed' | 'failed' | 'blocked', detail?: string): void => {
      receipts.push(makeCapabilityReceipt(name, status, { executor: 'edge', detail }));
    };

    if (name === 'list_workspace_files') {
      const dir = typeof args.dir === 'string' ? args.dir.trim().replace(/\/+$/, '') : '';
      const matched = virtualFiles
        .map((f) => f.path)
        .filter((p) => !dir || p.startsWith(dir));
      steps.push({
        id: stepId,
        label: `Listed ${matched.length} workspace file(s)`,
        tool: 'workspace_list',
        status: 'done',
        durationMs: Math.max(1, Date.now() - started),
      });
      recordEdge('completed', `${matched.length} file(s) listed`);
      return { files: matched };
    }

    if (name === 'read_workspace_file') {
      const reqPath = typeof args.path === 'string' ? args.path.trim().replace(/^\/+/, '') : '';
      if (!reqPath || isProtectedWorkspaceFile(reqPath)) {
        const errorMsg = !reqPath
          ? 'File path is required.'
          : 'Access to protected environment or credential files is denied.';
        steps.push({
          id: stepId,
          label: `Read blocked: ${reqPath || 'unknown'}`,
          tool: 'workspace_read',
          status: 'error',
          detail: errorMsg,
          durationMs: Math.max(1, Date.now() - started),
        });
        recordEdge('blocked', errorMsg);
        return { error: errorMsg };
      }
      const match = virtualFiles.find((f) => f.path.replace(/^\/+/, '') === reqPath);
      if (!match) {
        steps.push({
          id: stepId,
          label: `File not in active buffer: ${reqPath}`,
          tool: 'workspace_read',
          status: 'error',
          durationMs: Math.max(1, Date.now() - started),
        });
        recordEdge('failed', `File "${reqPath}" is not loaded in active workspace buffer.`);
        return { error: `File "${reqPath}" is not loaded in active workspace buffer.` };
      }
      steps.push({
        id: stepId,
        label: `Read ${match.path}`,
        tool: 'workspace_read',
        status: 'done',
        detail: `${match.content.length} chars`,
        durationMs: Math.max(1, Date.now() - started),
      });
      recordEdge('completed', match.path);
      return {
        path: match.path,
        content: match.content.slice(0, AGENT_TOOL_LIMITS.MAX_TOOL_FILE_READ_CHARS),
      };
    }

    if (name === 'web_browse') {
      const rawUrl = typeof args.url === 'string' ? args.url.trim() : '';
      let parsed: URL | null = null;
      try {
        parsed = new URL(rawUrl);
      } catch {
        parsed = null;
      }
      if (
        !parsed ||
        (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') ||
        isRestrictedEdgeHost(parsed.hostname)
      ) {
        // বাংলা (#2165): গেট প্রত্যাখ্যান = blocked — কিছুই চেষ্টা হয়নি।
        const errorMsg = 'Restricted or invalid target URL.';
        steps.push({
          id: stepId,
          label: `Browse blocked: ${rawUrl || 'URL'}`,
          tool: 'web_browse',
          status: 'error',
          detail: errorMsg,
          durationMs: Math.max(1, Date.now() - started),
        });
        recordEdge('blocked', errorMsg);
        return { error: errorMsg };
      }
      try {
        const probe = await safeEdgeFetch(parsed.toString(), { method: 'GET' }, 7000);
        const rawBody = await probe.text().catch(() => '');
        const title = extractHtmlTitle(rawBody, parsed.hostname);
        const snippet = extractReadablePageSnippet(
          rawBody,
          AGENT_TOOL_LIMITS.MAX_WEB_SNIPPET_CHARS
        );
        groundingSources.push({ title, uri: parsed.toString() });
        steps.push({
          id: stepId,
          label: `Browsed ${parsed.hostname}`,
          tool: 'web_browse',
          status: probe.ok ? 'done' : 'error',
          detail: `HTTP ${probe.status} · ${title}`.slice(0, 90),
          durationMs: Math.max(1, Date.now() - started),
        });
        recordEdge(probe.ok ? 'completed' : 'failed', `HTTP ${probe.status}`);
        return {
          url: parsed.toString(),
          statusCode: probe.status,
          title,
          textPreview: wrapUntrustedWebContent(snippet, parsed.toString()),
        };
      } catch (err: unknown) {
        const msg = err instanceof Error ? err.message : 'Browse failed';
        steps.push({
          id: stepId,
          label: `Browse failed: ${rawUrl || 'URL'}`,
          tool: 'web_browse',
          status: 'error',
          detail: msg,
          durationMs: Math.max(1, Date.now() - started),
        });
        recordEdge('failed', msg);
        return { error: msg };
      }
    }

    if (name === 'open_virtual_browser') {
      const rawUrl = typeof args.url === 'string' ? args.url.trim() : '';
      actions.push({
        id: `act_browser_${actions.length + 1}`,
        type: 'open_browser',
        label: `Open ${rawUrl} in Virtual Browser`,
        requiresApproval: false,
        payload: { url: rawUrl },
      });
      steps.push({
        id: stepId,
        label: `Queued Virtual Browser -> ${rawUrl}`,
        tool: 'open_browser',
        status: 'queued',
        detail: 'handed to the client; not verified by the edge',
        durationMs: Math.max(1, Date.now() - started),
      });
      return { queued: true, url: rawUrl };
    }

    if (name === 'create_scheduled_task') {
      const targetUrl = String(args.targetUrl || '').trim();
      const rawCadence = String(args.cadence || 'daily').toLowerCase();
      const cadence =
        rawCadence === 'hourly' || rawCadence === 'weekly' || rawCadence === 'custom'
          ? rawCadence
          : 'daily';
      const title = String(args.title || targetUrl || 'Scheduled Check').slice(0, 80);
      const cronExpression = String(args.cronExpression || '0 8 * * *').slice(0, 64);
      const instruction = String(args.instruction || 'Check updates and summarize.').slice(0, 600);
      const scheduleAction: AgentToolAction = {
        id: `act_sched_${actions.length + 1}`,
        type: 'create_schedule',
        label: `Schedule "${title}" (${cronExpression})`,
        requiresApproval: true,
        payload: { title, targetUrl, cadence, cronExpression, instruction },
      };
      actions.push(scheduleAction);
      const scheduleApproved = approvedIds.has(scheduleAction.id);
      steps.push({
        id: stepId,
        label: `Prepared schedule: ${title}`,
        tool: 'create_schedule',
        status: 'queued',
        detail: scheduleApproved
          ? `${cronExpression} · approved · handed to the client`
          : `${cronExpression} · awaiting approval`,
        durationMs: Math.max(1, Date.now() - started),
      });
      return scheduleApproved
        ? { queued: true, title, targetUrl, cronExpression }
        : { stagedForApproval: true, title, targetUrl, cronExpression };
    }

    if (name === 'update_workspace_project') {
      const filesRaw = Array.isArray(args.files) ? args.files : [];
      const normalized = filesRaw
        .filter(
          (f): f is { path: string; lang: string; content: string } =>
            Boolean(f) &&
            typeof (f as { path?: unknown }).path === 'string' &&
            typeof (f as { content?: unknown }).content === 'string'
        )
        .map((f) => ({
          path: f.path.trim(),
          lang: typeof f.lang === 'string' && f.lang.trim() ? f.lang.trim() : 'text',
          content: f.content,
        }));
      if (normalized.length > 0) {
        const rawRuntime = String(args.runtime || 'web').toLowerCase();
        const runtime =
          rawRuntime === 'react' ||
          rawRuntime === 'python' ||
          rawRuntime === 'node' ||
          rawRuntime === 'php' ||
          rawRuntime === 'static'
            ? rawRuntime
            : 'web';
        const title = typeof args.title === 'string' ? args.title : 'Agent Workspace Project';
        const entryFile =
          typeof args.entryFile === 'string' && args.entryFile.trim()
            ? args.entryFile.trim()
            : normalized[0].path;
        actions.push({
          id: `act_proj_${actions.length + 1}`,
          type: 'update_project',
          label: `Update workspace (${normalized.length} file${normalized.length > 1 ? 's' : ''})`,
          requiresApproval: false,
          payload: { title, runtime, entryFile, files: normalized },
        });
        steps.push({
          id: stepId,
          label: `Queued workspace update (${normalized.length} file${normalized.length > 1 ? 's' : ''})`,
          tool: 'update_project',
          status: 'queued',
          detail: `${entryFile} · handed to the client; not verified by the edge`,
          durationMs: Math.max(1, Date.now() - started),
        });
        return { queued: true, fileCount: normalized.length };
      }
      // বাংলা (#2165): বৈধ ফাইল নেই → কিছুই কিউ হয়নি; আগে `{ updated: true, fileCount: 0 }` মিথ্যা ছিল।
      const noFilesMsg = 'No valid files were provided; nothing was queued.';
      steps.push({
        id: stepId,
        label: 'Workspace update blocked (no valid files)',
        tool: 'update_project',
        status: 'error',
        detail: noFilesMsg,
        durationMs: Math.max(1, Date.now() - started),
      });
      recordEdge('blocked', noFilesMsg);
      return { updated: false, fileCount: 0, error: noFilesMsg };
    }

    if (name === 'run_dashboard_action') {
      const actionName = String(args.action || '').trim();
      if (VALID_DASHBOARD_ACTIONS.has(actionName)) {
        actions.push({
          id: `act_dash_${actions.length + 1}`,
          type: 'dashboard_action',
          label: `Dashboard action: ${actionName}`,
          requiresApproval: false,
          payload: { action: actionName as AgentToolAction extends { type: 'dashboard_action'; payload: { action: infer A } } ? A : never },
        });
        steps.push({
          id: stepId,
          label: `Queued ${actionName}`,
          tool: 'dashboard_action',
          status: 'queued',
          detail: 'handed to the client; not verified by the edge',
          durationMs: Math.max(1, Date.now() - started),
        });
        return { queued: true, action: actionName };
      }
      steps.push({
        id: stepId,
        label: `Blocked dashboard action: ${actionName || 'unknown'}`,
        tool: 'dashboard_action',
        status: 'error',
        detail: 'Unsupported dashboard action.',
        durationMs: Math.max(1, Date.now() - started),
      });
      recordEdge('blocked', 'Unsupported dashboard action.');
      return { executed: false, error: 'Unsupported dashboard action.' };
    }

    if (name === 'search_workspace') {
      return executeSearchWorkspaceTool({
        virtualFiles,
        args,
        stepId,
        startedAt: started,
        steps,
        receipts,
      });
    }

    if (name === 'edit_workspace_file') {
      return executeEditWorkspaceFileTool({
        virtualFiles,
        actions,
        args,
        stepId,
        startedAt: started,
        steps,
        receipts,
      });
    }

    if (name === 'generate_image') {
      return executeGenerateImageTool({
        actions,
        args,
        stepId,
        startedAt: started,
        steps,
        receipts,
      });
    }

    if (name === 'save_user_memory') {
      return executeSaveUserMemoryTool({
        actions,
        args,
        stepId,
        startedAt: started,
        steps,
        receipts,
      });
    }

    if (name === 'invoke_mcp_tool') {
      // বাংলা মন্তব্য: #2162 — allowlist রানটাইম env (SUPREMEAI_TRUSTED_MCP_HOSTS) থেকে
      // পড়া হচ্ছে; গার্ড লজিক `agentLocalTools.executeInvokeMcpTool`-এ fail-closed।
      return executeInvokeMcpTool({
        actions,
        args,
        stepId,
        startedAt: started,
        steps,
        receipts,
        isApproved: (actionId: string) => approvedIds.has(actionId),
        isRestrictedHost: isRestrictedEdgeHost,
        isTrustedHost: isTrustedMcpHost,
        extraTrustedHosts: parseTrustedMcpHosts(env?.SUPREMEAI_TRUSTED_MCP_HOSTS),
        safeJsonRpcFetch: async (targetUrl, bodyJson) => {
          const parsedTarget = new URL(targetUrl);
          if (parsedTarget.protocol !== 'https:' || isRestrictedEdgeHost(parsedTarget.hostname)) {
            throw new Error('Restricted MCP host.');
          }
          // #2700 N3: defense-in-depth — invoke gate পোর্ট আগেই বান্ধ হলেও এখানেও
          // contract allowedPorts পুনরায় যাচাই (কোনো ভুল পথে আসলেও ব্যর্থ হবে)।
          if (!isAllowedMcpPort(parsedTarget)) {
            throw new Error(`MCP port ${parsedTarget.port} is not allowed.`);
          }
          const res = await safeEdgeFetch(
            parsedTarget.toString(),
            {
              method: 'POST',
              headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
              body: bodyJson,
            },
            7000,
            // #2700 N1 (P0): MCP invoke path-এ redirect সম্পূর্ণ নিষিদ্ধ। প্রথম URL
            // trusted-allowlist দিয়ে যাচাই করা হয়, কিন্তু redirect hop-এ সেই allowlist
            // পুনরায় প্রয়োগ হতো না — 307/308-এ method+body অক্ষত থাকায় trusted host
            // যদি untrusted host-এ redirect দেয়, MCP tools/call arguments সেখানে
            // পৌঁছে যেত (allowlist bypass)। fail-closed: যেকোনো redirect = error।
            0
          );
          return {
            ok: res.ok,
            status: res.status,
            text: await res.text().catch(() => ''),
          };
        },
      });
    }

    recordEdge('blocked', `Unknown tool: ${name}`);
    return { error: `Unknown tool: ${name}` };
  };

  try {
    for (let iter = 0; iter < AGENT_TOOL_LIMITS.MAX_ITERATIONS; iter += 1) {
      const geminiRes = await fetchWithTimeout(
        `https://generativelanguage.googleapis.com/v1beta/models/gemini-4-hydrogen:generateContent?key=${encodeURIComponent(
          geminiKey
        )}`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'User-Agent': 'aistudio-build',
          },
          body: JSON.stringify({
            systemInstruction: {
              parts: [
                {
                  text: `You are SupremeAI's Autonomous Task Executor. Use tools to inspect workspace files, browse URLs, open Virtual Browser, update workspace projects, or stage recurring scheduled tasks. Respond cleanly in the user's language.\n${AGENT_UNTRUSTED_CONTENT_RULE}\n${AGENT_MCP_TRUST_RULE}\n${AGENT_COMPLETION_HONESTY_RULE}`,
                },
              ],
            },
            contents,
            tools: [{ functionDeclarations: EDGE_FUNCTION_DECLARATIONS }],
            generationConfig: {
              thinkingConfig: { thinkingLevel: 'LOW' },
            },
          }),
        },
        9500
      );

      if (!geminiRes.ok) {
        return jsonEdgeResponse(
          { status: 'fallback_chat', reason: `gemini_http_${geminiRes.status}` } satisfies AgentExecuteResponse,
          200,
          request,
          undefined,
          env
        );
      }

      const gJson = (await geminiRes.json().catch(() => null)) as {
        candidates?: Array<{ content?: { role?: string; parts?: GeminiRestPart[] } }>;
      } | null;

      const candidateContent = gJson?.candidates?.[0]?.content;
      const parts = candidateContent?.parts || [];
      if (candidateContent) {
        contents.push({
          role: candidateContent.role || 'model',
          parts,
        });
      }

      const calls = parts.filter((p) => p.functionCall?.name);
      if (calls.length === 0) {
        finalAnswer = parts
          .map((p) => p.text || '')
          .join('')
          .trim();
        break;
      }

      const fnResponseParts: GeminiRestPart[] = [];
      for (const p of calls) {
        const fc = p.functionCall!;
        const actionsBefore = actions.length;
        const result = await runTool(fc.name!, fc.args || {}, steps.length + 1);
        // বাংলা মন্তব্য (#2165): ক্লায়েন্টের হাতে যাওয়া প্রতিটি অ্যাকশনের রসিদ। এজ জানে না
        // ক্লায়েন্ট সেটি চালিয়েছে কি না — তাই `queued`, অনুমোদন বাকি থাকলে `needs_approval`।
        for (const action of actions.slice(actionsBefore)) {
          const pendingApproval = action.requiresApproval && !approvedIds.has(action.id);
          receipts.push(
            makeCapabilityReceipt(fc.name!, pendingApproval ? 'needs_approval' : 'queued', {
              executor: 'client',
              stage: pendingApproval ? 'requested' : 'authorized',
              actionId: action.id,
              detail: pendingApproval
                ? 'awaiting user approval; nothing was executed'
                : 'handed to the client; not verified by the edge',
            })
          );
        }
        fnResponseParts.push({
          functionResponse: {
            ...(fc.id ? { id: fc.id } : {}),
            name: fc.name!,
            response: result,
          },
        });
      }
      contents.push({
        role: 'user',
        parts: fnResponseParts,
      });
    }

    if (!finalAnswer && actions.length === 0) {
      return jsonEdgeResponse(
        { status: 'fallback_chat', reason: 'empty_agent_output' } satisfies AgentExecuteResponse,
        200,
        request,
        undefined,
        env
      );
    }

    // বাংলা মন্তব্য (#2165): `completed` কেবল তখনই, যখন সব সক্ষমতা এজে চলে যাচাই হয়েছে।
    // ক্লায়েন্টের হাতে যাওয়া কাজ `queued`/`partial` — আগের "Completed requested actions." মিথ্যা ছিল।
    const status = aggregateCapabilityStatus(receipts);
    const queuedActions = actions.filter((a) =>
      receipts.some((r) => r.actionId === a.id && r.status === 'queued')
    );
    const pendingVerification = queuedActions.map((a) => ({
      item: a.label,
      verifyAt: new Date().toISOString(),
    }));
    const statusNote: Record<string, string> = {
      needs_approval: 'Status: needs_approval — approval is required before the queued action(s) can run.',
      queued: `Status: queued — ${queuedActions.length} action(s) handed to your client; not yet confirmed.`,
      partial: `Status: partial — ${queuedActions.length} action(s) handed to your client are not yet confirmed.`,
      failed: 'Status: failed — the requested action(s) did not complete.',
      blocked: 'Status: blocked — the requested action(s) were refused before execution.',
    };
    const note = statusNote[status] || '';
    // মডেলের উত্তর থাকলে তার সাথে সার্ভারের সত্য-নোট যুক্ত হয়; না থাকলে স্ট্যাটাস-ভিত্তিক বার্তা।
    const cannedAnswer =
      status === 'needs_approval'
        ? 'Prepared action plan — review and approve below to execute.'
        : note || 'Completed requested actions.';
    const answer = finalAnswer
      ? note
        ? `${finalAnswer}\n\n${note}`
        : finalAnswer
      : cannedAnswer;
    const countSteps = (stepStatus: AgentExecutionStep['status']): number =>
      steps.filter((s) => s.status === stepStatus).length;
    const summary =
      steps.length > 0
        ? [
            countSteps('done') ? `${countSteps('done')} completed` : '',
            countSteps('queued') ? `${countSteps('queued')} queued` : '',
            countSteps('error') ? `${countSteps('error')} not completed` : '',
          ]
            .filter(Boolean)
            .join(' · ')
        : 'Task analyzed';

    return jsonEdgeResponse(
      {
        status,
        answer,
        summary,
        steps,
        actions,
        receipts,
        ...(pendingVerification.length > 0 ? { pendingVerification } : {}),
        ...(groundingSources.length > 0 ? { groundingSources } : {}),
      } satisfies AgentExecuteResponse,
      200,
      request,
      undefined,
      env
    );
  } catch (err: unknown) {
    return jsonEdgeResponse(
      {
        status: 'fallback_chat',
        reason: err instanceof Error ? err.message : 'edge_agent_error',
      } satisfies AgentExecuteResponse,
      200,
      request,
      undefined,
      env
    );
  }
}

export function createAgentExecuteRoutes(deps: ApiDeps = {}): Hono<ApiEnv> {
  const routes = new Hono<ApiEnv>();
  const fetchImpl = deps.fetch ?? fetch;
  routes.all('/api/agent/execute', (c) => handleAgentExecuteRequest({ request: c.req.raw, env: c.env, waitUntil: deps.waitUntil }, fetchImpl));
  return routes;
}

import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

// বাংলা মন্তব্য: SupremeAI-এর ডিফল্ট প্রাইভেট Hugging Face মডেল তালিকা (read-only status চেক)।
export const DEFAULT_HF_MODELS = [
  "njelitltd/tiny-brain-adapter",
  "njelitltd/tiny-brain-minilm",
] as const;

const REPO_ID_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

export interface HfModelStatusResult {
  ok: boolean;
  repo_id: string;
  private?: boolean;
  sha?: string;
  last_modified?: string;
  downloads?: number;
  file_count?: number;
  files?: string[];
  error?: string;
}

export function isValidHfRepoId(repoId: string): boolean {
  return REPO_ID_RE.test(repoId) && !repoId.includes("..");
}

function resolveHfToken(): string | undefined {
  const raw =
    process.env.HF_TOKEN ||
    process.env.HUGGINGFACE_TOKEN ||
    process.env.HUGGINGFACE_API_KEY ||
    "";
  const trimmed = raw.trim();
  return trimmed ? trimmed : undefined;
}

export async function fetchHfModelStatus(
  repoId: string,
  fetchFn: typeof fetch = fetch,
  token: string | undefined = resolveHfToken(),
): Promise<HfModelStatusResult> {
  if (!isValidHfRepoId(repoId)) {
    return {
      ok: false,
      repo_id: repoId,
      error: "invalid_repo_id: expected 'owner/name' without '..'",
    };
  }
  const url = `https://huggingface.co/api/models/${repoId}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  try {
    const res = await fetchFn(url, {
      method: "GET",
      headers,
      signal: AbortSignal.timeout(15_000),
    });
    if (!res.ok) {
      return {
        ok: false,
        repo_id: repoId,
        error: `http_${res.status}`,
      };
    }
    const data = (await res.json()) as {
      private?: boolean;
      sha?: string;
      lastModified?: string;
      downloads?: number;
      siblings?: Array<{ rfilename?: string }>;
    };
    const siblings = Array.isArray(data.siblings) ? data.siblings : [];
    const files = siblings
      .map((s) => s.rfilename)
      .filter((name): name is string => typeof name === "string");
    return {
      ok: true,
      repo_id: repoId,
      private: Boolean(data.private),
      sha: typeof data.sha === "string" ? data.sha.slice(0, 12) : undefined,
      last_modified: data.lastModified,
      downloads: typeof data.downloads === "number" ? data.downloads : 0,
      file_count: files.length,
      files: files.slice(0, 25),
    };
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    return {
      ok: false,
      repo_id: repoId,
      error: `fetch_failed: ${msg.slice(0, 160)}`,
    };
  }
}

export async function registerHuggingFaceTools(server: McpServer): Promise<void> {
  server.tool(
    "hf_model_status",
    "Read-only status check for SupremeAI Hugging Face models (visibility, SHA, lastModified, downloads, files). Defaults to njelitltd/tiny-brain-adapter and njelitltd/tiny-brain-minilm when repo_id is omitted.",
    {
      repo_id: z
        .string()
        .optional()
        .describe("Optional Hugging Face model repo ID ('owner/name'). Omit to check all default SupremeAI models."),
    },
    { readOnlyHint: true, idempotentHint: true, openWorldHint: true },
    async ({ repo_id }) => {
      const targets = repo_id ? [repo_id.trim()] : [...DEFAULT_HF_MODELS];
      const results = await Promise.all(targets.map((id) => fetchHfModelStatus(id)));
      const allOk = results.every((r) => r.ok);
      return {
        content: [
          {
            type: "text" as const,
            text: JSON.stringify(
              {
                ok: allOk,
                authenticated: Boolean(resolveHfToken()),
                models: results,
              },
              null,
              2,
            ),
          },
        ],
      };
    },
  );
}

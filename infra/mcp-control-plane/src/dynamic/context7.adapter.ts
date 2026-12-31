import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

/**
 * Context7 Documentation Adapter
 * Provides AI clients with up-to-date documentation for popular libraries and frameworks
 * Exposes docs as MCP resources for direct reading
 */

interface DocSource {
  name: string;
  url: string;
  description: string;
  category: string;
}

// Built-in documentation sources
const BUILTIN_DOC_SOURCES: DocSource[] = [
  { name: "supabase", url: "https://supabase.com/docs", description: "Supabase documentation", category: "database" },
  { name: "vercel", url: "https://vercel.com/docs", description: "Vercel deployment docs", category: "deployment" },
  { name: "render", url: "https://render.com/docs", description: "Render deployment docs", category: "deployment" },
  { name: "cloudflare", url: "https://developers.cloudflare.com", description: "Cloudflare developer docs", category: "infrastructure" },
  { name: "nextjs", url: "https://nextjs.org/docs", description: "Next.js framework docs", category: "framework" },
  { name: "fastapi", url: "https://fastapi.tiangolo.com", description: "FastAPI framework docs", category: "framework" },
  { name: "typescript", url: "https://www.typescriptlang.org/docs", description: "TypeScript documentation", category: "language" },
  { name: "python", url: "https://docs.python.org/3", description: "Python documentation", category: "language" },
];

/**
 * Register Context7 documentation tools and resources
 */
export async function registerContext7Adapter(server: McpServer): Promise<void> {
  // ── Unified Documentation Query Tool ──
  (server as any).tool(
    "docs.query",
    "Unified documentation search and discovery tool. If query is provided, searches doc snippets; if omitted, lists available doc sources.",
    {
      query: z.string().optional().describe("Search query string (optional — omit to list all available sources)"),
      source: z.string().optional().describe("Specific doc source to filter"),
      limit: z.number().optional().describe("Max search results (default: 5)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ query, source, limit }: { query?: string; source?: string; limit?: number }) => {
      try {
        if (query && query.trim().length > 0) {
          const results = await searchDocs(query, source, limit ?? 5);
          return { content: [{ type: "text" as const, text: JSON.stringify(results, null, 2) }] };
        }
        return {
          content: [{
            type: "text" as const,
            text: JSON.stringify({
              sources: BUILTIN_DOC_SOURCES,
              count: BUILTIN_DOC_SOURCES.length,
              categories: [...new Set(BUILTIN_DOC_SOURCES.map(s => s.category))],
            }, null, 2),
          }],
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text" as const, text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  // Documentation Search Tool
  server.tool(
    "docs.search",
    "Search across all documentation sources for a query. Returns relevant documentation snippets.",
    {
      query: z.string().describe("Search query"),
      source: z.string().optional().describe("Specific doc source to search"),
      limit: z.number().optional().describe("Max results to return"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ query, source, limit }) => {
      const results = await searchDocs(query, source, limit ?? 5);
      return {
        content: [{ type: "text" as const, text: JSON.stringify(results, null, 2) }],
      };
    }
  );

  // Documentation Fetch Tool
  // বাংলা মন্তব্য (#3147, লাইভ-অডিট Fix 7): আগে url বাধ্যতামূলক ছিল অথচ description
  // "URL or topic" বলত — topic-only কল validation-এ মরত। এখন url optional;
  // topic দিলে পরিচিত doc-source-এর অফিসিয়াল URL-এ resolve হয়।
  server.tool(
    "docs.fetch",
    "Fetch a documentation page as readable text by URL or topic. topic matches a known doc source (supabase, vercel, render, cloudflare, nextjs, fastapi, typescript, python) when no url is given.",
    {
      url: z.string().optional().describe("Full URL of the documentation page (or omit and pass topic)"),
      topic: z.string().optional().describe("Known doc source name (e.g. fastapi, nextjs) resolved to its official docs URL"),
    },
    { readOnlyHint: true, idempotentHint: true, openWorldHint: true },
    async ({ url, topic }) => {
      const content = await fetchDocPage(url, topic);
      return {
        content: [{ type: "text" as const, text: content }],
      };
    }
  );

  // List Available Docs
  server.tool(
    "docs.list",
    "List all available documentation sources",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      return {
        content: [{
          type: "text" as const,
          text: JSON.stringify({
            sources: BUILTIN_DOC_SOURCES,
            count: BUILTIN_DOC_SOURCES.length,
            categories: [...new Set(BUILTIN_DOC_SOURCES.map(s => s.category))],
          }, null, 2),
        }],
      };
    }
  );

  // Documentation Resources
  // FIX: SDK resource registration argument order is (name, uriTemplate, ...).
  // Passing ("docs-" + doc.name, "docs://" + doc.name) ensures the URI matches
  // the 'docs://...' scheme and prevents 'JSON-RPC -32603: Invalid URL' on resources/read.
  for (const doc of BUILTIN_DOC_SOURCES) {
    server.resource(
      "docs-" + doc.name,
      "docs://" + doc.name,
      { description: doc.description, mimeType: "text/markdown" },
      async () => {
        return {
          contents: [{
            uri: "docs://" + doc.name,
            mimeType: "text/markdown",
            text: "# " + doc.name + "\n\n" + doc.description + "\n\nURL: " + doc.url + "\nCategory: " + doc.category,
          }],
        };
      }
    );
  }

  console.error("[MCP] Context7 Documentation Adapter registered");
}

async function searchDocs(query: string, source?: string, limit: number = 5): Promise<unknown[]> {
  const sources = source
    ? BUILTIN_DOC_SOURCES.filter(s => s.name.includes(source.toLowerCase()))
    : BUILTIN_DOC_SOURCES;

  return sources
    .filter(s =>
      s.name.toLowerCase().includes(query.toLowerCase()) ||
      s.description.toLowerCase().includes(query.toLowerCase()) ||
      s.category.toLowerCase().includes(query.toLowerCase())
    )
    .slice(0, limit)
    .map(s => ({
      name: s.name,
      url: s.url,
      description: s.description,
      category: s.category,
      relevance: calculateRelevance(query, s),
    }));
}

async function fetchDocPage(url?: string, topic?: string): Promise<string> {
  try {
    // বাংলা মন্তব্য (#3147): topic-only কলে পরিচিত doc-source URL-এ resolve; অজানা topic-এ সৎ এরর।
    let target = url?.trim();
    if (!target && topic?.trim()) {
      const source = BUILTIN_DOC_SOURCES.find((s) => s.name === topic.trim().toLowerCase());
      if (!source) {
        const known = BUILTIN_DOC_SOURCES.map((s) => s.name).join(", ");
        return `Unknown docs topic '${topic.trim()}'. Known topics: ${known}. Alternatively pass a full 'url'.`;
      }
      target = source.url;
    }
    if (!target) {
      return "Provide either 'url' (full documentation page URL) or 'topic' (known doc source name).";
    }
    let normalized: URL;
    try {
      normalized = new URL(target);
    } catch {
      return `Invalid documentation URL: '${target}'`;
    }
    if (normalized.protocol !== "http:" && normalized.protocol !== "https:") {
      return `Unsupported documentation URL scheme: '${normalized.protocol}' (only http/https)`;
    }
    const response = await fetch(normalized, { signal: AbortSignal.timeout(15_000) });
    if (!response.ok) {
      return "Failed to fetch documentation: " + response.status + " " + response.statusText;
    }
    const text = await response.text();
    const contentType = response.headers.get("content-type") ?? "";
    // বাংলা মন্তব্য (#3147): আগে কাঁচা HTML ফেরত যেত (টোকেন-বাজেয়াপ্তি)। এখন HTML হলে
    // হালকা টেক্সট-এক্সট্র্যাকশন (নতুন কোনো dependency নয়) — markdown/markdown-ish সোর্স আগের মতোই।
    const isHtml = contentType.includes("html") || /^\s*<(?:!doctype|html|head|body|div|section)/i.test(text);
    const body = isHtml ? htmlToReadableText(text) : text;
    return body.substring(0, 5000) + (body.length > 5000 ? "\n\n... (truncated)" : "");
  } catch (error) {
  console.error(error instanceof Error ? error.name : "error");
    return "Error fetching documentation: " + String(error);
  }
}

/**
 * বাংলা মন্তব্য (#3147): শূন্য-dependency HTML→টেক্সট — script/style ব্লক ফেলে
 * ব্লক-লেভেল ট্যাগগুলো নতুন লাইনে ভেঙে বাকি ট্যাগ ছাঁটা হয়। পূর্ণ markdown-কনভার্টার
 * নয় (উদ্দেশ্যই তা নয় — firecrawl_scrape সেই কাজ করে); লক্ষ্য শুধু পাঠযোগ্য টেক্সট।
 */
/**
 * বাংলা মন্তব্য (#3147 follow-up, CodeQL): আগের রেগেক্স-ভিত্তিক sanitizer-কে CodeQL
 * js/incomplete-multi-character-sanitization / bad-tag-filter / double-escaping
 * অসম্পূর্ণ বলে ধরেছিল (রেগেক্স HTML-পার্সিং বাইপাসযোগ্য)। এটি নিরাপত্তা-sanitizer
 * নয় — ডকুমেন্টেশন প্রদর্শনের জন্য পাঠ্য নিষ্কাশন; তাই রেগেক্স নয়, একক-পাস
 * অক্ষর-স্টেট-মেশিন — প্রতিটি অক্ষর ঠিক একবার দেখা হয়, অসম্পূর্ণ-ম্যাচ-শ্রেণির
 * সমস্যাই ওঠে না। নিষ্কাশন থেকে বাদ: script/style/noscript/svg ব্লক, কমেন্ট, ট্যাগ।
 */
export function htmlToReadableText(html: string): string {
  const DROP_TO_CLOSE = new Set(["script", "style", "noscript", "svg", "head"]);
  const BLOCK_CLOSE_TAGS = new Set([
    "p", "div", "section", "article", "li", "h1", "h2", "h3", "h4", "h5", "h6",
    "tr", "pre", "blockquote", "br", "table", "ul", "ol", "dl",
  ]);
  const ENTITIES: Record<string, string> = {
    "&nbsp;": " ", "&amp;": "&", "&lt;": "<", "&gt;": ">",
    "&quot;": '"', "&#39;": "'", "&apos;": "'",
  };
  let out = "";
  let i = 0;
  let dropUntil: string | null = null; // বর্তমানে বাদ-দেওয়া ব্লকের শেষ-ট্যাগ
  while (i < html.length) {
    const ch = html[i];
    if (dropUntil) {
      // বাদ-ব্লকের ভেতরে: ক্লোজিং ট্যাগের খোঁজ (case-insensitive)
      if (ch === "<" && html[i + 1] === "/") {
        const closeEnd = html.indexOf(">", i);
        if (closeEnd === -1) break;
        const name = html.slice(i + 2, closeEnd).trim().toLowerCase();
        if (name === dropUntil) {
          dropUntil = null;
          i = closeEnd + 1;
          out += "\n";
          continue;
        }
      }
      i += 1;
      continue;
    }
    if (ch === "<") {
      if (html.startsWith("!--", i + 1)) {
        // কমেন্ট: প্রথম --> পর্যন্ত বাদ
        const end = html.indexOf("-->", i);
        i = end === -1 ? html.length : end + 3;
        continue;
      }
      const tagEnd = html.indexOf(">", i);
      if (tagEnd === -1) break; // অসম্পূর্ণ ট্যাগ — বাকিটা আবর্জনা, বাদ
      const rawTag = html.slice(i + 1, tagEnd).trim();
      const closing = rawTag.startsWith("/");
      const name = (closing ? rawTag.slice(1) : rawTag).split(/[\s/>]/)[0]?.toLowerCase() ?? "";
      if (!closing && DROP_TO_CLOSE.has(name)) {
        // সত্যিকারের খোলা ব্লক (যেমন <script src=...>) — ক্লোজিং পর্যন্ত সব বাদ
        const selfClosing = rawTag.endsWith("/");
        if (selfClosing) {
          i = tagEnd + 1;
        } else {
          dropUntil = name;
          i = tagEnd + 1;
        }
        continue;
      }
      if (name === "br" || (!closing && BLOCK_CLOSE_TAGS.has(name)) || (closing && BLOCK_CLOSE_TAGS.has(name))) {
        out += "\n";
        i = tagEnd + 1;
        continue;
      }
      i = tagEnd + 1;
      continue;
    }
    if (ch === "&") {
      // সীমিত পরিচিত এন্টিটি-সেট — অজানা এন্টিটি যেমন-আছে থাকে (নিরাপদ, আক্ষরিক)
      let matched = false;
      for (const [entity, decoded] of Object.entries(ENTITIES)) {
        if (html.startsWith(entity, i)) {
          out += decoded;
          i += entity.length;
          matched = true;
          break;
        }
      }
      if (!matched) {
        out += ch;
        i += 1;
      }
      continue;
    }
    out += ch;
    i += 1;
  }
  // হোয়াইটস্পেস সংকোচন
  return out.replace(/[ \t]+/g, " ").replace(/\n\s*\n\s*\n+/g, "\n\n").trim();
}

function calculateRelevance(query: string, source: DocSource): number {
  const q = query.toLowerCase();
  let score = 0;
  if (source.name.toLowerCase().includes(q)) score += 0.5;
  if (source.description.toLowerCase().includes(q)) score += 0.3;
  if (source.category.toLowerCase().includes(q)) score += 0.2;
  return Math.min(score, 1);
}

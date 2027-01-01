/**
 * Dependency-free minimal ZIP reader for GitHub Actions artifact archives.
 *
 * বাংলা মন্তব্য (2027-01-01): offload করা heavy job-গুলো supremeai-public-এ চলে এবং
 * শেষ হলে `core-pr-ci-callback.yml` তাদের পুরো log zip private artifact-এ
 * (`core-pr-<PR>-ci-logs-<public_run_id>` / `core-<kind>-logs-<id>`, ৩০ দিন) রেখে
 * public run delete করে দেয়। Tower-এ artifact পড়ার কোনো উপায় ছিল না, তাই purge-এর
 * পর agent-রা সেই log আর দেখত না। GitHub-এর artifact zip হলো সাধারণ deflate
 * archive — central directory পড়ে একটি entry inflate করাই যথেষ্ট; নতুন npm
 * dependency (supply-chain surface) যোগ না করে `node:zlib` দিয়েই করা হলো।
 */
import { inflateRawSync } from "node:zlib";

const EOCD_SIG = 0x06054b50;
const CEN_SIG = 0x02014b50;
const LOC_SIG = 0x04034b50;

/** ডাউনলোড করা archive-এর সর্বোচ্চ আকার (artifact log zip সাধারণত < 2 MiB)। */
export const MAX_ZIP_BYTES = 32 * 1024 * 1024;
/** একটি entry inflate করার সর্বোচ্চ আকার (zip-bomb প্রহর)। */
export const MAX_ENTRY_BYTES = 64 * 1024 * 1024;

export interface ZipEntry {
  name: string;
  method: number;
  compressedSize: number;
  size: number;
  localOffset: number;
}

export function listZipEntries(buf: Buffer): ZipEntry[] {
  if (buf.length < 22) throw new Error("zip: too short");
  // EOCD-র পরে ৬৫৫৩৫ বাইট পর্যন্ত comment থাকতে পারে — শেষ থেকে খোঁজা।
  const minEocd = Math.max(0, buf.length - 22 - 65535);
  let eocd = -1;
  for (let i = buf.length - 22; i >= minEocd; i--) {
    if (buf.readUInt32LE(i) === EOCD_SIG) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) throw new Error("zip: end of central directory not found");
  const count = buf.readUInt16LE(eocd + 10);
  const cdOffset = buf.readUInt32LE(eocd + 16);
  const entries: ZipEntry[] = [];
  let p = cdOffset;
  for (let n = 0; n < count; n++) {
    if (p + 46 > buf.length || buf.readUInt32LE(p) !== CEN_SIG) break;
    const nameLen = buf.readUInt16LE(p + 28);
    const extraLen = buf.readUInt16LE(p + 30);
    const commentLen = buf.readUInt16LE(p + 32);
    entries.push({
      name: buf.subarray(p + 46, p + 46 + nameLen).toString("utf8"),
      method: buf.readUInt16LE(p + 10),
      compressedSize: buf.readUInt32LE(p + 20),
      size: buf.readUInt32LE(p + 24),
      localOffset: buf.readUInt32LE(p + 42),
    });
    p += 46 + nameLen + extraLen + commentLen;
  }
  return entries;
}

export function readZipEntry(buf: Buffer, entry: ZipEntry): Buffer {
  const o = entry.localOffset;
  if (o + 30 > buf.length || buf.readUInt32LE(o) !== LOC_SIG) {
    throw new Error(`zip: bad local header for ${entry.name}`);
  }
  const start = o + 30 + buf.readUInt16LE(o + 26) + buf.readUInt16LE(o + 28);
  const data = buf.subarray(start, start + entry.compressedSize);
  if (entry.method === 0) return Buffer.from(data);
  if (entry.method === 8) {
    if (entry.size > MAX_ENTRY_BYTES) throw new Error(`zip: entry ${entry.name} too large`);
    return inflateRawSync(data);
  }
  throw new Error(`zip: unsupported compression method ${entry.method} for ${entry.name}`);
}

/** artifact zip-এর ভেতরের log ফাইল বাছাই: নির্দিষ্ট path মিল, নইলে বড় .txt/.log। */
export function pickLogEntry(entries: ZipEntry[], path?: string): ZipEntry | null {
  const files = entries.filter((e) => !e.name.endsWith("/"));
  if (!files.length) return null;
  if (path) {
    const wanted = path.replace(/^\/+/, "").toLowerCase();
    const exact = files.find((e) => e.name.toLowerCase() === wanted);
    if (exact) return exact;
    const partial = files.filter((e) => e.name.toLowerCase().includes(wanted));
    if (partial.length === 1) return partial[0];
    if (partial.length > 1) return null; // অস্পষ্ট — caller তালিকা দেখিয়ে জিজ্ঞেস করবে
  }
  const textual = files.filter((e) => /\.(txt|log|out|err)$/i.test(e.name));
  const pool = textual.length ? textual : files;
  return pool.reduce((best, e) => (e.size > best.size ? e : best), pool[0]);
}

// #1596 — hermetic CI preload: `NODE_OPTIONS=--import ./scripts/test-no-network.mjs`.
// বাংলা মন্তব্য: Tower unit battery লোকালি ~৭৫টা লাইভ fetch করে (onrender.com production
// সার্ভিস, api.github.com, Infisical)। CI-তে সেগুলো free Render instance জাগাবে আর flaky
// হবে — তাই fetch স্পষ্ট network error দেয়, ঠিক অফলাইন sandbox-এর মতো (যেখানে battery সবুজ)।
globalThis.fetch = async (input) => {
  const target = typeof input === "string" ? input : input?.url ?? String(input);
  let host = "unknown";
  try { host = new URL(target).hostname; } catch { host = `non-url:${String(target).slice(0, 40)}`; }
  throw new TypeError(`network disabled in hermetic test run (host: ${host})`);
};

// বাংলা (#2580 D): "+" মেনু থেকে Video Studio-তে prompt prefill হস্তান্তর —
// শুধু session-এর জন্য; mount-এ read হয়ে মুছে যায় (persist নয়)।
export const VIDEO_STUDIO_PREFILL_KEY = 'supremeai:video-studio-prefill';

export function writeVideoStudioPrefill(prompt: string): void {
  const clean = prompt.trim();
  if (!clean || typeof window === 'undefined') return;
  try {
    window.sessionStorage.setItem(VIDEO_STUDIO_PREFILL_KEY, clean);
  } catch {
    // storage blocked — deep-link তবু খুলবে, prefill ছাড়াও চলবে
  }
}

export function takeVideoStudioPrefill(): string | null {
  if (typeof window === 'undefined') return null;
  try {
    const value = window.sessionStorage.getItem(VIDEO_STUDIO_PREFILL_KEY);
    if (value) window.sessionStorage.removeItem(VIDEO_STUDIO_PREFILL_KEY);
    return value && value.trim() ? value.trim() : null;
  } catch {
    return null;
  }
}

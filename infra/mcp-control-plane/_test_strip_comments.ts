/** Strip line comments and block comments while keeping string literals intact,
 *  so prose inside explanatory comments can never satisfy or defeat a code-shape
 *  assertion (#2681 precedent). */
export function stripComments(s: string): string {
  let out = "";
  let i = 0;
  while (i < s.length) {
    if (s.startsWith("//", i)) {
      while (i < s.length && s[i] !== "\n") i++;
    } else if (s.startsWith("/*", i)) {
      const close = s.indexOf("*/", i + 2);
      i = close === -1 ? s.length : close + 2;
    } else if (s.startsWith('"', i) || s.startsWith("'", i) || s.startsWith("`", i)) {
      const q = s[i];
      out += s[i++];
      while (i < s.length && s[i] !== q) {
        if (s[i] === "\\") out += s[i++];
        out += s[i++] ?? "";
      }
      if (i < s.length) out += s[i++];
    } else {
      out += s[i++];
    }
  }
  return out;
}

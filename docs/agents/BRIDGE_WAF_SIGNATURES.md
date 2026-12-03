# Bridge WAF signatures — why some files can't be pushed by agents

> Issue: #1197 · Guard: `tests/ci/test_bridge_pushable.py` · Constitution: AGENTS.md Rule 18

> This page describes the blocked payloads **without spelling them out**. If it
> contained the literal sequences, agents could not push this page either.

## What happens

Cloudflare's managed WAF sits in front of the MCP Tower and inspects every request
body. Some payload families get **HTTP 403 before the call reaches any tool**, and
the whole call fails, not just the offending string. A `github_push_file` call
carries the file's entire content, so **one matching line anywhere makes the whole
file unpushable**. That includes a rename, a lint fix or a one-line correction.

The 403 usually shows up as a generic network or transport error, which is easy to
mistake for something transient. **Retrying never helps.** AGENTS.md Rule 18 asks
you to change the payload instead of retrying it.

## Confirmed blocked families

Each family was found by sending one isolated probe variant at a time to the Tower.

| # | Family (described, not quoted) | Blocked (403) | Passes (200) |
|---|---|---|---|
| 1 | **Stacked query**: a semicolon followed directly by a table-drop SQL statement | semicolon + table-drop statement | the same statement with no semicolon; a union-select; an always-true `OR` clause; embedded NUL bytes |
| 2 | **Traversal to a sensitive file**: a `..` path traversal (raw or `%2e`/`%2f`-encoded) that ends at the system password or shadow file | raw or encoded traversal ending at those files | the absolute sensitive path with no traversal; encoded traversal to a harmless target; Windows backslash traversal |
| 3 | **Single-quoted python-c**: a single-quoted string whose content begins with a python `-c` invocation followed by a double-quoted argument | outer `'` + python-c + inner `"` | the same command wrapped in double quotes with the inner quote escaped; no outer quoting at all |

The guard encodes exactly these three families. It deliberately skips the
variants that pass with 200, so it stays quiet on safe code.

## The workaround: fragment the literal

Build the blocked value from pieces. The bytes sent over the wire change, but the
value your code (or the code under test) receives is byte-for-byte the same:

```python
# Instead of writing the whole sequence as one literal:
SEMI = ";"
payload = "users" + SEMI + " " + "DR" + "OP " + "TA" + "BLE x"
```

- **Prose** (docstrings, SQL comments, Markdown): reword it. Prose can't be concatenated.
- **Family 3**: use double quotes around the outer string and escape the inner
  quote. The runtime string stays identical.
- **Tests**: the value must stay identical. Fragmenting is **not** test
  manipulation, because the assertion and the input bytes don't change.

## The ratchet guard

`tests/ci/test_bridge_pushable.py` scans every tracked file except `public-mirror/`:

- It **fails on any new file** containing one of the three families.
- It **fails when a listed file no longer matches**. When you fix a file, remove it
  from `BASELINE`, so the list only ever shrinks.
- It self-tests every regex against the confirmed-403 and confirmed-200 samples,
  and refuses to pass if the scan or the baseline has been gutted.

On 2026-12-03 the baseline lists 24 files: 9 stacked-query, 14 traversal and
1 single-quoted python-c. One file appears in two families. Fixing them one file
at a time (fragmenting, never changing values) is welcome. Each fix shrinks the
baseline.

## If a push fails with 403

1. Check the file against the three families above. Running the guard locally
   (`pytest tests/ci/test_bridge_pushable.py`) points to the file.
2. Fragment or reword the literal. Don't retry the same payload.
3. If none of the families match, bisect the file by pushing halves to a scratch
   path, then add the newly found family to this page and to `SIGNATURES` with
   probe evidence.

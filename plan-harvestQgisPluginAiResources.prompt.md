# Plan: Harvest AI Resources from All QGIS Plugin Repos

**TL;DR** — Download `plugins.xml` from the QGIS plugin registry, extract every plugin's source `repository` URL, filter to GitHub-hosted repos, then use the GitHub Contents API (authenticated with `GITHUB_TOKEN`) to probe each repo for known AI tool configuration files. Download all hits, organize them into type-based subdirectories, and produce an `index.csv` table tracking which file came from which plugin and repo.

---

## Phase 1 — Setup

**Step 1.** Create the project Python script at `c:\Users\LAST MILE\Documents\qgis_plugins\ai_resources\harvest.py`.

**Step 2.** Create output directory structure (the script creates these automatically on first run):
```
ai_resources/
  agents/          ← AGENTS.md, .agent.md, .devin/ files
  instructions/    ← copilot-instructions.md, .instructions.md, CLAUDE.md
  prompts/         ← .prompt.md files
  rules/           ← .cursorrules, .cursor/rules/*.mdc, .windsurfrules, .clinerules
  aider/           ← .aider.conf.yml, CONVENTIONS.md
  amazonq/         ← .amazonq/rules/ files
  misc/            ← anything else that matches the wildcard probe
  index.csv        ← master table
  plugins_raw.xml  ← cached copy of plugins.xml
```

**Step 3.** Install the only third-party dependency: `pip install requests`.

---

## Phase 2 — Acquire Plugin List

**Step 4.** Download `plugins.xml` from:
```
https://plugins.qgis.org/plugins/plugins.xml?qgis=3.34

https://plugins.qgis.org/plugins/plugins.xml?qgis=4.0
```
with a browser-like User-Agent header (`QGIS/3.34 Python`). Cache to `plugins_raw.xml`. If that URL fails (returns non-XML), fall back to `?qgis=3.28` then `?qgis=3.22`.

> The XML uses `<pyqgis_plugin>` elements with child elements: `<repository>`, `<tracker>`, `<author_name>`, `<name>`, `<version>`, `<download_url>`, `<homepage>`.

**Step 5.** Parse with `xml.etree.ElementTree`. For each `<pyqgis_plugin>`, extract:
- `plugin_name` (attribute `name` on the element)
- `plugin_id` (attribute or `<file_name>`)
- `repository` URL
- `author`

**Step 6.** Filter to repos where the `repository` URL matches the regex:
```
https?://(www\.)?github\.com/([^/]+)/([^/\s]+)
```
Extract `owner` and `repo` from the match groups. Deduplicate by `(owner, repo)` — multiple plugin versions share the same repo. Log skipped repos (non-GitHub) to `skipped_repos.txt`.

Expected: ~1500–2000 unique GitHub repos out of 3000+ plugins.

---

## Phase 3 — Probe Each Repo for AI Files

**Step 7.** Define the canonical list of AI resource file paths to probe. GET each repo tree
```
GET https://api.github.com/repos/{owner}/{repo}/git/trees/HEAD?recursive=1
Authorization: token {GITHUB_TOKEN}
```
once and check for the presence of these files using the GitHub Contents API. For each target file, call:
```GET https://api.github.com/repos/{owner}/{repo}/contents/{path}
Authorization: token {GITHUB_TOKEN}
```


**Target paths (probe each individually):**

| Category | Paths to check |
|---|---|
| Copilot instructions | `.github/copilot-instructions.md` |
| Copilot instructions files | `.github/instructions/*.instructions.md` |
| Copilot prompt files | `.github/prompts/*.prompt.md` |
| Copilot agent files | `.github/*.agent.md` |
| Claude / Codex | `CLAUDE.md`, `AGENTS.md` |
| Cursor rules (flat) | `.cursorrules` |
| Cursor rules (dir) | `.cursor/rules/` (list dir, then get each `.mdc` file) |
| Windsurf | `.windsurfrules` |
| Cline | `.clinerules` |
| RooCline | `.roo/` (list dir) |
| Aider | `.aider.conf.yml`, `CONVENTIONS.md` |
| Amazon Q | `.amazonq/` (list dir, then fetch `rules/*.md`) |
| Devin | `.devin/` (list dir) |
| Generic copilot | `copilot-instructions.md` (repo root) |
| VS Code workspace AI | `.vscode/*.instructions.md` |

For directory probes (paths ending in `/`): call the contents API on the directory, parse the JSON array, then fetch each `.md` / `.mdc` / `.yml` file within.

**Step 7. Rate limiting strategy:**
- Always send `Authorization: token {GITHUB_TOKEN}` (5000 req/hr limit).
- After each response, read `X-RateLimit-Remaining`. If ≤ 10, sleep until `X-RateLimit-Reset` Unix timestamp + 5 seconds.
- On 404 → file absent, continue.
- On 403 (secondary rate limit) → exponential backoff: sleep 60s, then 120s, then 240s, then abort.
- On any other non-200 → log to `errors.log` and continue.


**Step 8. Checkpointing:** Maintain a `checkpoint.json` that stores the set of `(owner, repo)` pairs already processed. On startup, load it and skip already-done repos. This allows resuming interrupted runs safely.

---

## Phase 4 — Download & Organize Files

**Step 9.** For each found file, download the raw content. GitHub Contents API returns base64-encoded content in the `content` field — decode and write binary.

**Step 10.** Determine the target subdirectory using this mapping:

| File pattern | Destination folder |
|---|---|
| `**/copilot-instructions.md`, `**.instructions.md` | `instructions/` |
| `**.prompt.md` | `prompts/` |
| `AGENTS.md`, `**.agent.md`, `.devin/**` | `agents/` |
| `CLAUDE.md` | `instructions/` |
| `.cursorrules`, `**.mdc` | `rules/` |
| `.windsurfrules`, `.clinerules` | `rules/` |
| `.aider.conf.yml`, `CONVENTIONS.md` | `aider/` |
| `.amazonq/**`, `.roo/**` | `amazonq/` or `rules/` |
| anything else | `misc/` |

**Step 11.** File naming: to avoid collisions, save as:
```
{owner}__{repo}__{sanitized_path}
```
where sanitized path replaces `/` with `__`. Example:
```
qgisai__qgis-copilot__.github__copilot-instructions.md
```

---

## Phase 5 — Build the Index Table

**Step 12.** Write (append mode per row) to `index.csv` with columns:
```
plugin_name, plugin_author, repository_url, owner, repo, file_path_in_repo,
resource_category, local_filename, github_api_url, retrieved_at (ISO8601)
```

**Step 13.** After the full run, also generate `summary.md` — a human-readable markdown table grouping counts by `resource_category`, listing the top 10 plugins with the most AI files, and a full table with one row per found file linking back to the source repo.

---

## Phase 6 — Script Structure

**`harvest.py` top-level functions:**

```python
main()
  load_checkpoint()
  download_plugins_xml()          # Phase 2
  parse_plugin_repos()            # returns List[PluginRecord]
  filter_github_repos()           # returns List[GitHubRepo]
  for repo in repos:
    if already_done: skip
    results = probe_repo(repo)    # Phase 3 — returns List[FoundFile]
    for f in results:
      download_and_save(f)        # Phase 4
      append_to_index(f)          # Phase 5
    mark_done(repo)               # checkpoint

probe_repo(repo) -> List[FoundFile]
  # calls GitHub Contents API for each target path
  # handles dirs by listing then fetching each child

download_and_save(found_file)
  # decodes base64, writes to correct subfolder

rate_limit_guard(response)
  # reads headers, sleeps if needed
```

**Error handling:**
- All network errors caught; written to `errors.log` with timestamp + context.
- Never crash on a single bad repo; always continue to next.
- At end, print summary: total repos scanned, total files found, errors count.

---

## Relevant Files

- `c:\Users\LAST MILE\Documents\qgis_plugins\ai_resources\harvest.py` — main script to create
- `c:\Users\LAST MILE\Documents\qgis_plugins\ai_resources\index.csv` — output table (created by script)
- `c:\Users\LAST MILE\Documents\qgis_plugins\ai_resources\summary.md` — human-readable report (created by script)
- `c:\Users\LAST MILE\Documents\qgis_plugins\ai_resources\checkpoint.json` — resume state (created by script)
- `c:\Users\LAST MILE\Documents\qgis_plugins\ai_resources\plugins_raw.xml` — cached XML (created by script)

---

## Verification

1. **Dry-run test:** Run against a single known repo (e.g., `https://github.com/qgis/QGIS`) and confirm a file is fetched and a row appears in `index.csv`.
2. **Rate limit check:** After 100 repos, log remaining rate limit — should be well above 0.
3. **Script resumability:** Kill mid-run, restart, confirm it skips already-done repos and doesn't duplicate rows in `index.csv`.
4. **Output validity:** Open `index.csv` in any spreadsheet tool and confirm columns are correct and all `local_filename` paths exist on disk.
5. **Full run time estimate:** ~2000 repos × ~20 API calls/repo = ~40,000 requests. At 5000 req/hr = ~8 hours wall time (rate-limit bound). The script should log progress `(N/2000 repos done)` every 50 repos.

---

## Decisions

- **Scope:** Only GitHub-hosted repos. Non-GitHub repos (GitLab, Bitbucket, self-hosted) are logged to `skipped_repos.txt` but not scanned — they require separate API logic.
- **CONVENTIONS.md:** Included because it is a common Aider pattern, but will produce false positives. The `resource_category` column makes it easy to filter later.
- **No git cloning:** Using GitHub Contents API (per-file HTTP) rather than `git clone` — far faster and uses far less disk space for 2000 repos.
- **Deduplication:** Only one scan per unique `(owner, repo)` pair, regardless of how many plugin versions point at the same repo.

---

## Further Considerations

1. **GitLab support (optional extension):** ~200 plugins use GitLab repos. The GitLab API is similar (`/api/v4/projects/{id}/repository/files/{path}`). Recommend implementing only after the GitHub-only run validates the approach.
2. **CONVENTIONS.md false positives:** Consider adding a content-sniff step — only categorize it as `aider/` if the file body contains keywords like `aider`, `llm`, `ai assistant`, or `pair programming`.
3. **Wildcard discovery (future):** GitHub's code search API (`/search/code?q=copilot-instructions+repo:owner/repo`) can find AI files in unexpected paths. Uses the search rate limit (30 req/min with token). Could be a second-pass option for repos that return zero results from direct probing.

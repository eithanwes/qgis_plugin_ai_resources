# QGIS Plugins AI Resource Harvester

Scans every QGIS plugin repository listed in the official [QGIS Plugins registry](https://plugins.qgis.org/) and downloads any AI tool configuration files it finds — GitHub Copilot instructions, Claude CLAUDE.md, Cursor rules, AGENTS.md, and more.

A ready-to-use set of pre-harvested files is included in [`qgis_plugin_ai_resources/`](qgis_plugin_ai_resources/).

---

## Pre-harvested files

The [`qgis_plugin_ai_resources/`](qgis_plugin_ai_resources/) folder contains files already collected from the QGIS plugin ecosystem, organised by type:

| Folder | What's in it |
|---|---|
| `instructions/` | GitHub Copilot `.github/copilot-instructions.md` files |
| `agents/` | `AGENTS.md` and `.agent/AGENTS.md` files (Codex, Amp, etc.) |
| `misc/` | `CLAUDE.md` files (Claude / Anthropic) |
| `rules/` | `.cursorrules` files (Cursor IDE) |

`index.csv` lists every file with its source plugin, repository URL, and original path.

You can use these files directly as reference or inspiration for your own QGIS plugin projects according to the plugin license.

---

## Run the harvester yourself

The harvester re-scans all ~2 000 QGIS plugin repos and downloads any AI config files it finds.

### Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) (recommended) **or** pip
- A GitHub personal access token (strongly recommended — unauthenticated requests are rate-limited to 60/hour)

### Setup

```bash
# clone the repo
git clone https://github.com/YOUR_USERNAME/qgis-plugin-ai-resources
cd qgis-plugin-ai-resources

# install dependencies with uv
uv sync

# or with pip
pip install requests python-dotenv
```

Set your GitHub token (copy `.env.example` to `.env` and fill it in, or export the variable):

```bash
# .env
GITHUB_TOKEN=ghp_...
```

```powershell
# PowerShell
$env:GITHUB_TOKEN = 'ghp_...'
```

### Quick test (1 repo)

```bash
uv run python harvest.py --outdir ./my_harvest --limit 1
```

### Full harvest

```bash
uv run python harvest.py --outdir ./my_harvest
```

The full scan covers ~2 000 repos and takes roughly half an hour with a token (GitHub allows 5 000 authenticated requests/hour). The script saves progress to `checkpoint.json` and can be resumed if interrupted.

### Re-use a cached plugins list

```bash
uv run python harvest.py --outdir ./my_harvest --plugins-xml ./my_harvest/plugins_raw.xml
```

### Output structure

```
my_harvest/
  agents/          ← AGENTS.md, .agent/AGENTS.md, .devin/ files
  instructions/    ← copilot-instructions.md, .instructions.md files
  prompts/         ← .prompt.md files
  rules/           ← .cursorrules, .windsurfrules, .clinerules, .cursor/rules/*.mdc
  aider/           ← .aider.conf.yml, CONVENTIONS.md
  amazonq/         ← .amazonq/rules/ files
  misc/            ← CLAUDE.md and anything else matched
  index.csv        ← master table (plugin, repo, file, category, timestamp)
  checkpoint.json  ← resume state
  plugins_raw.xml  ← cached plugins.xml from the registry
```

---

## Notes

- Only GitHub-hosted plugin repositories are scanned. Plugins hosted elsewhere (GitLab, Bitbucket, self-hosted) are skipped.
- The harvester first tries a single `git trees` API call per repo (fast, low quota usage), and falls back to probing individual paths if needed.
- Run `python run_test.py` for a fast sanity-check against a known repo.
- `test_single_repo.py` tests fetching specific paths from a known repo (requires `GITHUB_TOKEN`).
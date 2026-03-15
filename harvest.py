#!/usr/bin/env python3
"""Harvest AI-related resource files from QGIS plugin repos (GitHub-only).

Usage:
  python harvest.py --outdir ./ai_resources --limit 0

Requires: set environment variable GITHUB_TOKEN (recommended) for higher rate limits.
"""
from __future__ import annotations

import argparse
import base64
import csv
import datetime
import json
import logging
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    logging.warning("python-dotenv not available, skipping .env loading")

# Config
QGIS_XML_URLS = [
    "https://plugins.qgis.org/plugins/plugins.xml?qgis=3.44",
    "https://plugins.qgis.org/plugins/plugins.xml?qgis=3.34",
    "https://plugins.qgis.org/plugins/plugins.xml?qgis=3.28",
    "https://plugins.qgis.org/plugins/plugins.xml?qgis=3.22",
]
USER_AGENT = "QGIS-AI-Harvester/1.0"
GITHUB_API = "https://api.github.com"

# Files to probe (simple list + directory markers)
PROBE_PATHS = [
    ".github/copilot-instructions.md",
    ".github/instructions",
    ".github/prompts",
    "copilot-instructions.md",
    "CLAUDE.md",
    "AGENTS.md",
    ".cursorrules",
    ".cursor/rules",
    ".windsurfrules",
    ".clinerules",
    ".roo",
    ".aider.conf.yml",
    "CONVENTIONS.md",
    ".amazonq",
    ".devin",
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")


def download_plugins_xml(out_path: Path) -> Path | None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    for url in QGIS_XML_URLS:
        logging.info(f"Trying {url}")
        try:
            r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
        except Exception as e:
            logging.warning("Request failed: %s", e)
            continue
        if r.status_code == 200 and "<pyqgis_plugin" in r.text:
            out_path.write_text(r.text, encoding="utf-8")
            logging.info("Saved plugins xml to %s", out_path)
            return out_path
        logging.warning("Bad response %s from %s", r.status_code, url)
    return None


def parse_plugins_xml(xml_path: Path) -> list[dict]:
    tree = ET.parse(xml_path)
    root = tree.getroot()
    plugins = []
    for p in root.findall('.//pyqgis_plugin'):
        record = {}
        # find common children
        for child in p:
            record[child.tag] = child.text if child.text is not None else ""
        # also try attributes
        record.setdefault("name", p.get("name", record.get("name", "")))
        plugins.append(record)
    logging.info("Parsed %d plugin entries", len(plugins))
    return plugins


def is_github_repo(url: str) -> tuple[str, str] | None:
    if not url:
        return None
    m = re.match(r"https?://(?:www\.)?github\.com/([^/]+)/([^/\s]+)", url)
    if not m:
        return None
    owner = m.group(1)
    repo = m.group(2).rstrip(".git")
    return owner, repo


class GitHubSession:
    def __init__(self, token: str | None = None):
        self.s = requests.Session()
        headers = {"User-Agent": USER_AGENT}
        if token:
            headers["Authorization"] = f"token {token}"
        self.s.headers.update(headers)

    def get_contents(self, owner: str, repo: str, path: str):
        url = f"{GITHUB_API}/repos/{owner}/{repo}/contents/{path}"
        max_retries = 3
        for attempt in range(max_retries):
            try:
                r = self.s.get(url, timeout=30)
                self._handle_rate_limit(r)
                if r.status_code == 404:
                    return None
                if r.status_code == 200:
                    return r.json()
                logging.warning("GitHub API returned %s for %s/%s %s", r.status_code, owner, repo, path)
                return None
            except (requests.Timeout, requests.ConnectionError) as e:
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt  # exponential backoff: 1s, 2s, 4s
                    logging.debug("Timeout/connection error for %s/%s, retrying in %ds: %s", owner, repo, wait_time, e)
                    time.sleep(wait_time)
                else:
                    logging.warning("Failed to get contents %s/%s %s after %d retries", owner, repo, path, max_retries)
                    return None

    def _handle_rate_limit(self, response: requests.Response):
        try:
            rem = int(response.headers.get("X-RateLimit-Remaining", 0))
            reset = int(response.headers.get("X-RateLimit-Reset", 0))
        except Exception:
            return
        if rem <= 10:
            sleep_for = max(5, reset - int(time.time()) + 5)
            logging.warning("Approaching rate limit (remaining=%s). Sleeping %s seconds", rem, sleep_for)
            time.sleep(sleep_for)

    def get_repo(self, owner: str, repo: str):
        url = f"{GITHUB_API}/repos/{owner}/{repo}"
        r = self.s.get(url, timeout=30)
        self._handle_rate_limit(r)
        if r.status_code == 200:
            return r.json()
        logging.debug("Failed to get repo %s/%s: %s", owner, repo, r.status_code)
        return None

    def get_tree(self, owner: str, repo: str, branch: str, recursive: bool = True):
        q = "?recursive=1" if recursive else ""
        url = f"{GITHUB_API}/repos/{owner}/{repo}/git/trees/{branch}{q}"
        max_retries = 3
        for attempt in range(max_retries):
            try:
                r = self.s.get(url, timeout=60)
                self._handle_rate_limit(r)
                if r.status_code == 200:
                    return r.json()
                logging.debug("Failed to get tree for %s/%s@%s: %s", owner, repo, branch, r.status_code)
                return None
            except (requests.Timeout, requests.ConnectionError) as e:
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt  # exponential backoff: 1s, 2s, 4s
                    logging.debug("Timeout/connection error for tree %s/%s, retrying in %ds: %s", owner, repo, wait_time, e)
                    time.sleep(wait_time)
                else:
                    logging.warning("Failed to get tree %s/%s@%s after %d retries", owner, repo, branch, max_retries)
                    return None


def sanitize_local_name(owner: str, repo: str, path: str) -> str:
    safe = path.strip("/").replace("/", "__")
    return f"{owner}__{repo}__{safe}"


def save_file_from_contents(obj: dict, dest_dir: Path, owner: str, repo: str, path: str) -> Path | None:
    if obj is None:
        return None
    if isinstance(obj, list):
        # directory listing
        return None
    if obj.get("type") != "file":
        return None
    content_b64 = obj.get("content", "")
    if not content_b64:
        return None
    data = base64.b64decode(content_b64)
    fname = sanitize_local_name(owner, repo, path)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / fname
    with out.open("wb") as f:
        f.write(data)
    return out


def append_index(index_path: Path, row: dict):
    exists = index_path.exists()
    with index_path.open("a", newline='', encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def load_checkpoint(path: Path) -> set:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(tuple(x) for x in data.get("done", []))
    except Exception:
        return set()


def save_checkpoint(path: Path, done_set: set[tuple]):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"done": list(done_set)}
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def probe_and_download(owner: str, repo: str, gh: GitHubSession, outdir: Path, index_path: Path, plugin_name: str = "", plugin_author: str = "") -> int:
    # New: use Git Trees API to get the full file list in one request, then fetch matching files.
    found = 0
    try:
        repo_obj = gh.get_repo(owner, repo)
        branch = repo_obj.get("default_branch") if repo_obj and repo_obj.get("default_branch") else "master"
        tree = gh.get_tree(owner, repo, branch, recursive=True)
        if tree and isinstance(tree.get("tree"), list):
            for item in tree.get("tree", []):
                if item.get("type") != "blob":
                    continue
                path_in_repo = item.get("path")
                # match against probe list: exact or prefix
                match = False
                for p in PROBE_PATHS:
                    if path_in_repo == p or path_in_repo.startswith(p.rstrip('/') + '/') or path_in_repo.endswith(p):
                        match = True
                        break
                if not match:
                    continue
                # download raw content via raw.githubusercontent (does not consume API quota)
                raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path_in_repo}"
                try:
                    r = requests.get(raw_url, headers={"User-Agent": USER_AGENT}, timeout=30)
                except Exception:
                    continue
                if r.status_code != 200:
                    continue
                data = r.content
                fname = sanitize_local_name(owner, repo, path_in_repo)
                dest = outdir / guess_category(path_in_repo)
                dest.mkdir(parents=True, exist_ok=True)
                out = dest / fname
                with out.open("wb") as f:
                    f.write(data)
                found += 1
                append_index(index_path, make_index_row(plugin_name, plugin_author, owner, repo, path_in_repo, out))
            return found
    except Exception:
        logging.debug("Trees approach failed for %s/%s, falling back to API probes", owner, repo)

    # Fallback: original probing using contents API
    for p in PROBE_PATHS:
        if p.endswith("/") or p in (".github/instructions", ".github/prompts", ".cursor/rules", ".roo", ".amazonq", ".devin"):
            listing = gh.get_contents(owner, repo, p)
            if not listing:
                continue
            # listing can be a dict (single file) or list (directory)
            if isinstance(listing, dict):
                listing = [listing]
            for item in listing:
                if not isinstance(item, dict):
                    continue
                if item.get("type") != "file":
                    continue
                path_in_repo = item.get("path")
                content_obj = gh.get_contents(owner, repo, path_in_repo)
                if content_obj is None:
                    continue
                local = save_file_from_contents(content_obj, outdir / guess_category(path_in_repo), owner, repo, path_in_repo)
                if local:
                    found += 1
                    append_index(index_path, make_index_row(plugin_name, plugin_author, owner, repo, path_in_repo, local))
        else:
            obj = gh.get_contents(owner, repo, p)
            if obj is None:
                continue
            # if obj is dir, handle above; if file, save
            if isinstance(obj, dict) and obj.get("type") == "file":
                local = save_file_from_contents(obj, outdir / guess_category(p), owner, repo, p)
                if local:
                    found += 1
                    append_index(index_path, make_index_row(plugin_name, plugin_author, owner, repo, p, local))
    return found


def guess_category(path: str) -> str:
    path = path.lower()
    if "copilot" in path or path.endswith(".instructions.md"):
        return "instructions"
    if path.endswith(".prompt.md") or "/prompts/" in path:
        return "prompts"
    if path.endswith("agents.md") or path.endswith(".agent.md") or ".devin" in path:
        return "agents"
    if path.endswith(".mdc") or path.endswith(".cursorrules") or path.endswith(".windsurfrules") or path.endswith(".clinerules"):
        return "rules"
    if "aider" in path or path.endswith("conventions.md"):
        return "aider"
    if ".amazonq" in path:
        return "amazonq"
    return "misc"


def make_index_row(plugin_name, plugin_author, owner, repo, path_in_repo, local_path: Path) -> dict:
    return {
        "plugin_name": plugin_name,
        "plugin_author": plugin_author,
        "repository_url": f"https://github.com/{owner}/{repo}",
        "owner": owner,
        "repo": repo,
        "file_path_in_repo": path_in_repo,
        "resource_category": guess_category(path_in_repo),
        "local_filename": str(local_path),
        "github_api_url": f"{GITHUB_API}/repos/{owner}/{repo}/contents/{path_in_repo}",
        "retrieved_at": datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z"),
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--outdir", default="ai_resources")
    p.add_argument("--limit", type=int, default=0, help="Limit number of repos to process (0 = unlimited)")
    p.add_argument("--dry-run", action="store_true", help="Only process first repo for testing")
    p.add_argument("--plugins-xml", default=None, help="Path to cached plugins.xml to skip download")
    args = p.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    index_path = outdir / "index.csv"
    checkpoint_path = outdir / "checkpoint.json"
    raw_xml_path = outdir / "plugins_raw.xml"

    if args.plugins_xml:
        xml_src = Path(args.plugins_xml)
    else:
        xml_src = raw_xml_path
        if not xml_src.exists():
            res = download_plugins_xml(xml_src)
            if not res:
                logging.error("Failed to download plugins.xml; aborting")
                sys.exit(1)

    plugins = parse_plugins_xml(xml_src)

    # build unique github repo list
    repos = []
    seen = set()
    for rec in plugins:
        repo_url = rec.get("repository") or rec.get("homepage") or ""
        gh = is_github_repo(repo_url)
        if not gh:
            continue
        owner, repo = gh
        key = (owner, repo)
        if key in seen:
            continue
        seen.add(key)
        repos.append((owner, repo, rec.get("name", ""), rec.get("author", "")))

    logging.info("Found %d unique GitHub repos to scan", len(repos))

    token = os.environ.get("GITHUB_TOKEN")
    gh = GitHubSession(token)

    done = load_checkpoint(checkpoint_path)
    processed = 0
    total_found = 0

    limit = args.limit if args.limit > 0 else None

    for owner, repo, pname, pauthor in repos:
        if limit and processed >= limit:
            break
        key = (owner, repo)
        if key in done:
            continue
        try:
            found = probe_and_download(owner, repo, gh, outdir, index_path, plugin_name=pname, plugin_author=pauthor)
            logging.info("%s/%s -> %d files", owner, repo, found)
            total_found += found
        except Exception as e:
            logging.exception("Error processing %s/%s: %s", owner, repo, e)
        done.add(key)
        processed += 1
        if processed % 50 == 0:
            save_checkpoint(checkpoint_path, done)
    # final checkpoint
    save_checkpoint(checkpoint_path, done)

    logging.info("Done. Repos processed: %d; files fetched: %d", processed, total_found)


if __name__ == "__main__":
    main()

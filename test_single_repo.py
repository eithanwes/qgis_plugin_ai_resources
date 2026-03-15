import os
from pathlib import Path

from harvest import GitHubSession, guess_category, save_file_from_contents

owner = 'nkarasiak'
repo = 'qgis-mcp'
paths = ['CLAUDE.md', 'AGENTS.md', '.github/copilot-instructions.md', 'copilot-instructions.md']

outdir = Path('ai_resources_single')
outdir.mkdir(exist_ok=True)

token = os.environ.get('GITHUB_TOKEN')
if not token:
    print('GITHUB_TOKEN not set in environment')
    raise SystemExit(1)

gh = GitHubSession(token)

for p in paths:
    print('Probing', p)
    obj = gh.get_contents(owner, repo, p)
    if not obj:
        print('  not found')
        continue
    if isinstance(obj, list):
        for item in obj:
            if item.get('type') != 'file':
                continue
            path_in_repo = item.get('path')
            content_obj = gh.get_contents(owner, repo, path_in_repo)
            if not content_obj:
                continue
            local = save_file_from_contents(content_obj, outdir / guess_category(path_in_repo), owner, repo, path_in_repo)
            print('  saved', local)
    else:
        if obj.get('type') == 'file':
            local = save_file_from_contents(obj, outdir / guess_category(p), owner, repo, p)
            print('  saved', local)
        else:
            print('  unknown object type', obj.get('type'))

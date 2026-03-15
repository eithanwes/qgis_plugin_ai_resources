"""Small runner to test harvesting on a single known repo (dry run).

Usage:
  python run_test.py
"""
from pathlib import Path
from subprocess import run

OUT = Path("./ai_resources_test")
OUT.mkdir(exist_ok=True)

cmd = ["uv", "run", "python", "harvest.py", "--outdir", str(OUT), "--limit", "1"]
print("Running:", " ".join(cmd))
run(cmd, check=True)

"""Write the installed official environment to var for diagnostics."""
import json
from pathlib import Path
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from xr_lerobot.runtime_env import official_python

def main():
    python=official_python()
    script="import importlib.metadata,json; print(json.dumps({d.metadata['Name'].lower():d.version for d in importlib.metadata.distributions()}))"
    packages=json.loads(subprocess.check_output([str(python),'-c',script],text=True))
    target=ROOT/'var/environment.json';target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps({'python':str(python),'packages':packages},indent=2))
    print(target)
if __name__=='__main__':main()

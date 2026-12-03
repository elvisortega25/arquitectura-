import os
import subprocess
import sys
import time
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    settings = {key:value for key,value in os.environ.items() if key not in (
        "ANDINA_BRANCH", "ANDINA_PORT", "ANDINA_DB", "ANDINA_CENTRAL"
    )}
    processes = []
    try:
        for port, branch in [(8000, ""), (8001, "2")]:
            env = dict(settings, ANDINA_PORT=str(port), ANDINA_BRANCH=branch)
            processes.append(subprocess.Popen([sys.executable,"-m","backend.app"],cwd=root,env=env))
        while all(process.poll() is None for process in processes):
            time.sleep(0.25)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            process.wait()


if __name__ == "__main__":
    raise SystemExit(main())

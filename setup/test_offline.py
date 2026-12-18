"""Offline integration checks. Pass the folder containing the three release assets."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
assets = Path(sys.argv[1]).resolve(strict=True)
with tempfile.TemporaryDirectory(prefix='setup smoke ') as temp:
    test = Path(temp)
    exe = test / 'LiveWatch.exe'
    shutil.copyfile(root / exe.name, exe)
    entry = test / 'run.pyw'
    entry.parent.mkdir(exist_ok=True)
    entry.touch()

    def run(*args, expected=0):
        result = subprocess.run([str(exe), *args], cwd=test, timeout=600)
        if result.returncode != expected:
            raise RuntimeError((args, result.returncode, expected))

    run('--check', expected=2)
    run('--test-panel')
    bad = test / 'bad'
    bad.mkdir()
    (bad / 'LiveWatch-runtime-r1.zip').write_bytes(b'corrupt')
    run('--install-from', bad, '--basic', expected=1)
    run('--check', '--basic', expected=2)
    run('--install-from', assets, '--basic')
    run('--verify', '--basic')
    run('--check', expected=2)
    run('--install-from', assets)
    run('--verify')
    python = test / 'runtime/python/pythonw.exe'
    with python.open('r+b') as file:
        file.write(b'X')
    run('--check')
    run('--verify', expected=2)
    run('--install-from', assets)
    run('--verify')
    print('LiveWatch offline deployment OK')

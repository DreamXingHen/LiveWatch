"""Repack approved sources with a known portable runtime, then verify each copy."""
import argparse
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
APP = 'LiveWatch'
PREFIX = APP + '/'
RUNTIME = ('runtime/python/', 'pydeps/', 'vendor/')
RUNTIME_SHA = 'e66d530c2d3c475729a8775f8d478a793aacf5aa69ccf70f2f804b34dea54674'


def public_files():
    files = {}
    for name in (ROOT / 'scripts/public-files.txt').read_text(encoding='utf-8').splitlines():
        path = (ROOT / name).resolve()
        if path.relative_to(ROOT).as_posix() != name or name.startswith(RUNTIME):
            raise ValueError(name)
        files[name] = path.read_bytes()
        if name.endswith(('.py', '.pyw')):
            compile(files[name], name, 'exec')
    return files


def runtime(z):
    digest = hashlib.sha256()
    names = []
    for full in sorted(z.namelist()):
        name = full.removeprefix(PREFIX)
        if full.startswith(PREFIX) and name.startswith(RUNTIME):
            digest.update(name.encode() + b'\0' + hashlib.sha256(z.read(full)).digest())
            names.append(full)
    if digest.hexdigest() != RUNTIME_SHA:
        raise ValueError('运行文件与当前版本不一致，请使用同版的完整主包作为基础')
    return names


def verify(path, files):
    with ZipFile(path) as z:
        expected = set(runtime(z)) | {PREFIX + name for name in files}
        if len(z.namelist()) != len(expected) or set(z.namelist()) != expected:
            raise ValueError('ZIP 清单不一致')
        for name, data in files.items():
            if data != z.read(PREFIX + name):
                raise ValueError('ZIP 内容不同 ' + name)


def publish(folder, check=False):
    folder = Path(folder).resolve()
    mirror = (folder / APP).resolve()
    archive = folder / 'Release' / APP / (APP + '-Windows-x64.zip')
    if not mirror.is_dir() or not archive.is_file():
        raise FileNotFoundError('需要本地仓库和已有的完整主包 ' + str(archive))
    files = public_files()
    if not check:
        with NamedTemporaryFile(dir=archive.parent, delete=False) as temp:
            staged = Path(temp.name)
        try:
            with ZipFile(archive) as old, ZipFile(staged, 'w', ZIP_DEFLATED, compresslevel=4) as out:
                for name, data in files.items():
                    dest = (mirror / name).resolve()
                    if dest.relative_to(mirror).as_posix() != name:
                        raise ValueError(name)
                    if dest.exists() and dest.read_bytes() != data:
                        if PREFIX + name not in old.namelist() or old.read(PREFIX + name) != dest.read_bytes():
                            raise ValueError('本地仓库有独立修改，已停止 ' + name)
                    out.writestr(PREFIX + name, data)
                for name in runtime(old):
                    out.writestr(name, old.read(name))
            verify(staged, files)
            for name, data in files.items():
                dest = mirror / name
                if not dest.exists() or dest.read_bytes() != data:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
            staged.replace(archive)
        finally:
            staged.unlink(missing_ok=True)
    verify(archive, files)
    for name, data in files.items():
        if (mirror / name).read_bytes() != data:
            raise ValueError('本地仓库内容不同 ' + name)
    print(APP, len(files), 'files verified', archive)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    publish(args.folder, args.check)

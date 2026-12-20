"""Create a local .venv from an official Python 3.13 x64 installation."""
from collections import deque
import hashlib
import os
import sys
from pathlib import Path
import queue
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

from .paths import ROOT
from .requirements_status import missing_speech_files, speech_site
PYTHON_VERSION = '3.13.17'
PYTHON_INSTALLER_NAME = 'python-%s-amd64.exe' % PYTHON_VERSION
PYTHON_URL = 'https://www.python.org/ftp/python/%s/%s' % (PYTHON_VERSION, PYTHON_INSTALLER_NAME)
PYTHON_SHA256 = '5da012101ba2e17113a9a1cd901e9ce1441086f2b7ecb5de06ec94163899a190'
MIN_FREE_BYTES = 300 * 1024 * 1024


class SetupCancelled(RuntimeError):
    pass


def _check_cancel(event):
    if event is not None and event.is_set():
        raise SetupCancelled('已取消环境准备')


def _emit(log, message):
    if log:
        log(message)


def _progress(progress, value, message):
    if progress:
        progress(value, message)


def _clean_env(**extra):
    env = dict(os.environ)
    for key in ('PYTHONHOME', 'PYTHONPATH', 'PYTHONSTARTUP', 'VIRTUAL_ENV', 'PIP_TARGET', 'PIP_PREFIX', 'PIP_USER', 'PYTHONOPTIMIZE'):
        env.pop(key, None)
    env['PYTHONUTF8'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    env.update(extra)
    return env


def _no_window():
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def probe_python(executable):
    executable = Path(executable)
    if not executable.is_file():
        return None
    code = ('import ensurepip, struct, sys, venv, sysconfig; '
            'assert sysconfig.get_platform() == "win-amd64" and not sysconfig.get_config_var("Py_GIL_DISABLED"); '
            'print(sys.version_info[0], sys.version_info[1]); '
            'print(struct.calcsize("P") * 8); print(sys.executable)')
    try:
        result = subprocess.run([str(executable), '-s', '-P', '-c', code], capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=8, env=_clean_env(),
                                creationflags=_no_window())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 3 or lines[0] != '3 13' or lines[1] != '64':
        return None
    return Path(lines[2])


def _registry_python():
    try:
        import winreg
    except ImportError:
        return []
    paths = []
    key_path = r'Software\Python\PythonCore\3.13\InstallPath'
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (0, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive, key_path, 0, winreg.KEY_READ | view) as key:
                    for name in ('ExecutablePath', ''):
                        try:
                            value, _ = winreg.QueryValueEx(key, name)
                        except OSError:
                            continue
                        if value:
                            path = Path(value)
                            if path.suffix.lower() != '.exe':
                                path = path / 'python.exe'
                            paths.append(path)
            except OSError:
                pass
    return paths


def _launcher_pythons():
    launcher = shutil.which('py')
    if not launcher:
        return []
    paths = []
    try:
        listed = subprocess.run([launcher, '-0p'], capture_output=True, text=True, encoding='utf-8',
                                errors='replace', timeout=8, env=_clean_env(), creationflags=_no_window())
        for line in listed.stdout.splitlines():
            if '3.13' in line:
                match = re.search(r'([A-Za-z]:\\.*?python\.exe)', line, re.IGNORECASE)
                if match:
                    paths.append(Path(match.group(1)))
    except (OSError, subprocess.TimeoutExpired):
        pass
    return paths


def python_candidates(root=ROOT):
    root = Path(root)
    values = [root / 'runtime/python313/python.exe']
    values.extend(_registry_python())
    values.extend(_launcher_pythons())
    for name in ('python.exe', 'python3.exe', 'python', 'python3'):
        found = shutil.which(name)
        if found and 'windowsapps' not in found.lower():
            values.append(Path(found))
    local = os.environ.get('LOCALAPPDATA')
    if local:
        base = Path(local) / 'Programs/Python'
        values.extend(sorted(base.glob('Python313*/python.exe')))
        values.append(base / 'Python313/python.exe')
    program_files = os.environ.get('ProgramFiles')
    if program_files:
        values.append(Path(program_files) / 'Python313/python.exe')
    seen = set()
    for path in values:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        if resolved == (root / 'runtime/python/python.exe').resolve() or resolved.is_relative_to((root / '.venv').resolve()):
            continue
        yield path


def find_official_python(root=ROOT):
    for candidate in python_candidates(root):
        found = probe_python(candidate)
        if found is not None:
            return found
    return None


def venv_status(root=ROOT):
    root = Path(root)
    venv = root / '.venv'
    executable = venv / 'Scripts/python.exe'
    if not executable.is_file():
        if venv.exists():
            return 'broken', '.venv 不完整，请重建'
        return 'missing', '尚未创建 .venv'
    try:
        config = (venv / 'pyvenv.cfg').read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return 'broken', '.venv 配置不完整'
    if not re.search(r'(?m)^version\s*=\s*3\.13(?:\.|$)', config):
        return 'broken', '.venv 的 Python 版本与要求不符'
    if not speech_site(root):
        return 'broken', '.venv 的基础 Python 不可用，请重建'
    site = venv / 'Lib/site-packages'
    missing = missing_speech_files(site)
    if missing:
        return 'incomplete', '.venv 缺少依赖：' + '、'.join(missing)
    return 'ready', '.venv 已就绪'


def _valid_venv_python(root):
    return probe_python(Path(root) / '.venv/Scripts/python.exe') is not None


def installer_command(installer, runtime_dir):
    return [
        str(installer), '/quiet', 'InstallAllUsers=0', 'TargetDir=%s' % Path(runtime_dir),
        'PrependPath=0', 'AppendPath=0', 'Include_launcher=0', 'InstallLauncherAllUsers=0',
        'AssociateFiles=0', 'Shortcuts=0', 'Include_doc=0', 'Include_test=0',
        'Include_tcltk=1', 'Include_pip=1', 'Include_tools=0', 'CompileAll=0',
    ]


def download_installer(root=ROOT, *, log=None, progress=None, cancel_event=None):
    root = Path(root)
    setup_dir = root / '.setup'
    setup_dir.mkdir(parents=True, exist_ok=True)
    target = setup_dir / PYTHON_INSTALLER_NAME
    if target.is_file():
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest == PYTHON_SHA256:
            _emit(log, '复用已下载的官方 Python 安装包：%s' % target.name)
            return target
        target.unlink()
    part = target.with_suffix('.part')
    if part.exists():
        part.unlink()
    request = urllib.request.Request(PYTHON_URL, headers={'User-Agent': 'LiveWatch/1.0'})
    _emit(log, '正在从 Python 官网下载 %s' % PYTHON_INSTALLER_NAME)
    try:
        with urllib.request.urlopen(request, timeout=30) as response, part.open('wb') as output:
            total = int(response.headers.get('Content-Length') or 0)
            received = 0
            while True:
                if cancel_event and cancel_event.is_set():
                    raise SetupCancelled('已取消下载')
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                received += len(chunk)
                if total:
                    _progress(progress, round(received * 100 / total),
                              '下载 Python %.1f / %.1f MB' % (received / 1048576, total / 1048576))
        digest = hashlib.sha256(part.read_bytes()).hexdigest()
        if digest != PYTHON_SHA256:
            raise RuntimeError('Python 安装包校验失败，请检查网络后重试')
        os.replace(part, target)
        _emit(log, 'Python 安装包 SHA-256 校验通过')
        return target
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError('下载 Python 安装包失败：%s' % exc) from exc
    finally:
        if part.exists():
            part.unlink()


def _wait_installer(command, *, cancel_event=None, timeout=300):
    _check_cancel(cancel_event)
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=_no_window())
    deadline = time.monotonic() + timeout
    try:
        while process.poll() is None:
            # Let Windows finish the current installation transaction.
            if time.monotonic() > deadline:
                process.terminate()
                raise RuntimeError('Python 安装超时')
            time.sleep(0.1)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
    _check_cancel(cancel_event)
    return process.returncode


def install_python(root=ROOT, installer=None, *, log=None, progress=None, cancel_event=None):
    root = Path(root)
    runtime_dir = root / 'runtime/python313'
    _progress(progress, None, '安装 Python %s 到软件目录…' % PYTHON_VERSION)
    _emit(log, '安装目录：%s' % runtime_dir)
    log_path = root / '.setup/python-install.log'
    command = installer_command(installer, runtime_dir) + ['/log', str(log_path)]
    code = _wait_installer(command, cancel_event=cancel_event)
    executable = runtime_dir / 'python.exe'
    if code not in (0, 3010) or probe_python(executable) is None:
        raise RuntimeError('Python 安装失败（退出码 %s），详情见 %s' % (code, log_path))
    _emit(log, 'Python 已安装到软件目录')
    return executable


def run_streaming(command, *, log=None, cancel_event=None, env=None, cwd=None, timeout=1200):
    _check_cancel(cancel_event)
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                               bufsize=1, cwd=cwd, env=env or _clean_env(), creationflags=_no_window())
    lines = queue.Queue()
    tail = deque(maxlen=6)

    def read_output():
        try:
            for line in process.stdout:
                lines.put(line.rstrip('\r\n'))
        finally:
            lines.put(None)

    reader = threading.Thread(target=read_output, name='setup-output', daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout
    try:
        while True:
            _check_cancel(cancel_event)
            if time.monotonic() > deadline:
                raise RuntimeError('环境准备超时')
            try:
                line = lines.get(timeout=0.1)
            except queue.Empty:
                if process.poll() is not None and not reader.is_alive():
                    break
                continue
            if line is None:
                # EOF can precede the exit of a Windows venv launcher.
                try:
                    process.wait(timeout=max(0.1, deadline - time.monotonic()))
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError('环境准备超时') from exc
                break
            if line:
                tail.append(line)
                _emit(log, line)
    finally:
        if process.poll() is None and os.name == 'nt':
            # The venv launcher delegates to another Python process that owns pip.
            taskkill = Path(os.environ['SystemRoot']) / 'System32/taskkill.exe'
            try:
                subprocess.run([str(taskkill), '/T', '/F', '/PID', str(process.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=5, creationflags=_no_window())
            except (OSError, subprocess.TimeoutExpired):
                pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        process.wait()
        reader.join(timeout=1)
        if process.stdout is not None:
            try:
                process.stdout.close()
            except OSError:
                pass
    if process.returncode:
        detail = '\n'.join(tail)
        raise RuntimeError('命令执行失败（退出码 %s）%s' % (process.returncode,
                         ('：' + detail) if detail else ''))


def setup_environment(root=ROOT, *, log=None, progress=None, cancel_event=None):
    """Serialize writes across two LiveWatch instances opened in the same folder."""
    import msvcrt
    root = Path(root)
    _check_cancel(cancel_event)
    setup = root / '.setup'
    setup.mkdir(exist_ok=True)
    with (setup / 'speech.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError('另一份 LiveWatch 正在准备语音环境，请稍后重试') from exc
        return _prepare(root, log=log, progress=progress, cancel_event=cancel_event)


def _prepare(root, *, log, progress, cancel_event):
    root = Path(root)
    _check_cancel(cancel_event)
    state, _ = venv_status(root)
    venv = root / '.venv'
    venv_python = venv / 'Scripts/python.exe'
    verify = ('from importlib.metadata import version; '
              'from sherpa_onnx import OfflineRecognizer, KeywordSpotter, VoiceActivityDetector, SpeakerEmbeddingExtractor; '
              'from pypinyin.contrib.tone_convert import to_finals_tone; '
              'assert version("sherpa-onnx") == version("sherpa-onnx-core") == "2.0.0"; '
              'assert version("pypinyin") == "0.55.0"; '
              'print("语音依赖校验通过")')
    reusable = state in ('ready', 'incomplete') and _valid_venv_python(root)
    if reusable and state == 'ready':
        _progress(progress, None, '校验依赖…')
        try:
            run_streaming([str(venv_python), '-s', '-P', '-c', verify], log=log, cancel_event=cancel_event)
        except SetupCancelled:
            raise
        except (RuntimeError, OSError):
            _emit(log, '依赖无法加载，将保留旧环境并重新创建')
            reusable = False
        else:
            _progress(progress, 100, '.venv 已就绪')
            return venv_python
    if Path(sys.executable).resolve().is_relative_to(venv.resolve()) or any(
            getattr(mod, '__file__', None) and Path(mod.__file__).resolve().is_relative_to(venv.resolve())
            for mod in (sys.modules.get('sherpa_onnx'), sys.modules.get('pypinyin'))):
        raise RuntimeError('语音环境正在使用中，请关闭语音功能并重启主程序后重试')
    requirements = root / 'requirements-speech.txt'
    if not requirements.is_file():
        raise RuntimeError('缺少 requirements-speech.txt，请完整解压主程序包')
    free = shutil.disk_usage(root).free
    if free < MIN_FREE_BYTES:
        raise RuntimeError('磁盘剩余空间不足，至少需要约 300 MB')
    if reusable:
        _emit(log, '复用现有 .venv，继续补齐依赖')
        if not (venv / 'Lib/site-packages/pip/__main__.py').is_file():
            run_streaming([str(venv_python), '-m', 'ensurepip'], log=log, cancel_event=cancel_event)
    else:
        _progress(progress, 0, '检测 Python 3.13 x64…')
        python = find_official_python(root)
        _check_cancel(cancel_event)
        if python is None:
            installer = download_installer(root, log=log, progress=progress, cancel_event=cancel_event)
            _check_cancel(cancel_event)
            python = install_python(root, installer, log=log, progress=progress, cancel_event=cancel_event)
        else:
            _emit(log, '复用 Python：%s' % python)
        _check_cancel(cancel_event)
        _progress(progress, None, '创建 .venv…')
        _check_cancel(cancel_event)
        if venv.exists():
            backup = root / '.setup' / ('venv-backup-%d' % time.time_ns())
            backup.parent.mkdir(exist_ok=True)
            venv.rename(backup)
            _emit(log, '旧环境已保留在 %s' % backup)
        command = [str(python), '-m', 'venv', str(venv)]
        run_streaming(command, log=log, cancel_event=cancel_event, env=_clean_env())
    if not venv_python.is_file():
        raise RuntimeError('创建 .venv 失败')
    _progress(progress, None, '安装 requirements-speech.txt…')
    _emit(log, '正在安装唤醒、转录与声纹所需的语音依赖，首次下载可能需要几分钟')
    pip_env = _clean_env(PIP_DISABLE_PIP_VERSION_CHECK='1', PIP_NO_INPUT='1', PIP_PROGRESS_BAR='off')
    run_streaming([str(venv_python), '-m', 'pip', 'install', '--disable-pip-version-check',
                   '--no-input', '--only-binary=:all:', *(['--force-reinstall'] if reusable else []),
                   '-r', str(requirements)], log=log, cancel_event=cancel_event, env=pip_env)
    _progress(progress, None, '校验依赖…')
    run_streaming([str(venv_python), '-s', '-P', '-c', verify], log=log, cancel_event=cancel_event, env=_clean_env())
    state, message = venv_status(root)
    _check_cancel(cancel_event)
    if state != 'ready':
        raise RuntimeError(message)
    _progress(progress, 100, '.venv 已就绪')
    _emit(log, '运行环境准备完成：%s' % venv_python)
    return venv_python

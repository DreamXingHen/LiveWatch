"""Offline feature checks. No network or model loading."""
import importlib.util
import sys
from pathlib import Path

from .paths import ROOT

MODELS = {
    '本地视觉': ('LFM3-VL-2B-GGUF', ('LFM3-VL-2B-Q4_K_M.gguf', 'mmproj-LFM3-VL-2B-Q8_0.gguf')),
    '语音唤醒': ('Zipformer-KWS-ZH-EN', ('encoder.onnx', 'decoder.onnx', 'joiner.onnx', 'tokens.txt', 'en.phone')),
    '语音转录': ('Zipformer-CTC-Small-ZH-INT8', ('model.int8.onnx', 'tokens.txt')),
    '人声断句': ('', ('silero_vad.onnx',)),
    '声纹筛选': ('', ('campplus.onnx',)),
}


def speech_site(root=ROOT):
    env = root / '.venv'
    cfg = env / 'pyvenv.cfg'
    site = env / 'Lib/site-packages'
    if not cfg.is_file() or not site.is_dir() or not available(env / 'Scripts/python.exe'):
        return
    try:
        values = dict(line.split(' = ', 1) for line in cfg.read_text(encoding='utf-8').splitlines() if ' = ' in line)
        home = Path(values.get('home', ''))
        if not home.is_absolute() or not available(home / 'python.exe'):
            return
    except (OSError, ValueError):
        return
    if values.get('version', '').startswith(f'{sys.version_info.major}.{sys.version_info.minor}.'):
        return site


def enable_speech_packages(root=ROOT):
    """Embedded CPython ignores PYTHONPATH. Recheck after an in-place repair."""
    site = speech_site(root)
    if site is not None:
        if str(site) not in sys.path:
            sys.path.append(str(site))
        importlib.invalidate_caches()


def available(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def missing_speech_files(site):
    required = ('sherpa_onnx/__init__.py', 'sherpa_onnx/lib/onnxruntime.dll',
                'sherpa_onnx/lib/_sherpa_onnx.cp313-win_amd64.pyd', 'pypinyin/__init__.py')
    return [name for name in required if not available(site / name)]


def issues(root=ROOT):
    enable_speech_packages(root)
    result = {}
    specs = {m: importlib.util.find_spec(m) for m in ('sherpa_onnx', 'pypinyin')}
    missing = [m for m, spec in specs.items() if not spec or not spec.origin]
    if missing:
        result['语音环境'] = '缺少语音依赖（' + '、'.join(missing) + '），请在「环境与模型」自动创建或修复 .venv'
    elif any(Path(spec.origin).is_relative_to(root / '.venv') for spec in specs.values()):
        site = speech_site(root)
        if not site or missing_speech_files(site):
            result['语音环境'] = '语音依赖不完整，请在「环境与模型」修复 .venv'
    for feature, (directory, files) in MODELS.items():
        for name in files:
            if not available(root / 'models' / directory / name):
                result[feature] = '缺少模型 ' + (directory or name)
                break
    if not available(root / 'vendor/llama.cpp/llama-server.exe'):
        result['视觉引擎'] = '缺少 llama-server.exe，请完整解压主程序包'
    return result


def speech_issues(vad=False, verify=False, root=ROOT):
    wanted = ['语音环境', '语音唤醒', '语音转录']
    if vad:
        wanted.append('人声断句')
    if verify:
        wanted.append('声纹筛选')
    errors = issues(root)
    return [errors[key] for key in wanted if key in errors]

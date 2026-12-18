import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from dsh_live_watch.requirements_status import issues, MODELS


class OptionalModels(unittest.TestCase):
    def test_extracted_files_determine_status(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            before = issues(root)
            self.assertIn('本地视觉', before)
            directory, files = MODELS['本地视觉']
            dest = root / 'models' / directory
            dest.mkdir(parents=True)
            for name in files:
                (dest / name).write_bytes(b'x')
            self.assertNotIn('本地视觉', issues(root))
            self.assertIn('语音转录', issues(root))
            (dest / files[0]).write_bytes(b'')
            self.assertIn('本地视觉', issues(root))

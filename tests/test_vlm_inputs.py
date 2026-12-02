import base64
from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

from dsh_live_watch.config import Settings
from dsh_live_watch.core.events import FrameRef, Observation
from dsh_live_watch.runtime.session import Session
from dsh_live_watch.runtime.state import AppState
from dsh_live_watch.sources.vlm import Vlm

VALID_ASSESSMENT = '{"action":"silent","salience":0,"summary":"","reason":"","category":"other"}'


def jpeg(color, size=(60, 40)):
    output = BytesIO()
    Image.new("RGB", size, color).save(output, "JPEG")
    return output.getvalue()


class VlmInputs(unittest.TestCase):
    def test_reachable_service_is_unhealthy_for_inference_when_visual_request_fails(self):
        state = AppState()
        session = Session(Settings(vlm_enabled=True), state)
        self.addCleanup(session.close)
        session.apply_vlm()
        with patch.object(Vlm, 'health', return_value=True), \
                patch.object(Vlm, '_chat', side_effect=TimeoutError('超时')) as chat:
            session.refresh_vlm_health()
            session.refresh_vlm_health()
        chat.assert_called_once()
        self.assertEqual(state.snapshot()['vlm']['status'], 'ready')
        self.assertEqual(state.snapshot()['vlm']['inference_status'], 'error')
        self.assertIn('超时', state.snapshot()['vlm']['inference_detail'])

    def test_visual_events_update_status_after_the_initial_model_check(self):
        state = AppState()
        session = Session(Settings(vlm_enabled=True), state)
        self.addCleanup(session.close)
        session.apply_vlm()
        image = jpeg('blue')
        replies = [VALID_ASSESSMENT, '{}', VALID_ASSESSMENT]
        with patch.object(Vlm, 'health', return_value=True), patch.object(Vlm, '_chat', side_effect=replies):
            session.refresh_vlm_health()
            self.assertEqual(state.snapshot()['vlm']['inference_status'], 'ok')
            for index, expected in enumerate(['error', 'ok']):
                observation = Observation(FrameRef('fixture', 'desktop', index, 0), {'kind': 'change'},
                                          [('evidence', image)])
                cursor = session.events.seq
                session._assistant.submit(observation)
                self.assertTrue(session.events.wait(cursor, 1000))
                self.assertEqual(state.snapshot()['vlm']['inference_status'], expected)

    def test_visual_route_uses_current_frame_without_preset(self):
        self.check_input([("storyboard", jpeg("red")), ("evidence", jpeg("green"))], "green")

    def test_visual_route_prefers_roi_with_pixels_preserved(self):
        self.check_input([("storyboard", jpeg("red")), ("evidence", jpeg("green")),
                          ("roi:killfeed", jpeg("blue", (960, 120)))], "blue", (960, 120))

    def test_storyboard_only_does_not_trigger_local_inference(self):
        ob = SimpleNamespace(images=[("storyboard", jpeg("red"))], metadata={"kind": "change"})
        with patch.object(Vlm, "_chat") as chat:
            self.assertIsNone(Vlm().assess(ob, []))
            chat.assert_not_called()

    def check_input(self, images, expected, size=(60, 40)):
        ob = SimpleNamespace(images=images, metadata={"kind": "change"})
        with patch.object(Vlm, "_chat", return_value=VALID_ASSESSMENT) as chat:
            self.assertIsNotNone(Vlm().assess(ob, []))
        parts = chat.call_args.args[0][-1]["content"]
        image = next(part["image_url"]["url"] for part in parts if part["type"] == "image_url")
        with Image.open(BytesIO(base64.b64decode(image.split(",", 1)[1]))) as sent:
            r, g, b = sent.getpixel((0, 0))
            self.assertEqual(sent.size, size)
            self.assertEqual(("red", "green", "blue")[(r, g, b).index(max(r, g, b))], expected)

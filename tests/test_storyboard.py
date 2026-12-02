import unittest

import numpy as np

from dsh_live_watch.core.storyboard import Stamper


class StoryboardTests(unittest.TestCase):
    def test_visible_order_after_ring_wrap_matches_timeline(self):
        sheet = Stamper(cells=4, sheet_width=640, src_w=96, src_h=64)
        for seq in range(6):
            sheet.put(np.full((64, 96, 3), 20 * seq, np.uint8), seq, float(seq))
        visible = sheet.render()
        layout = sheet.layout()
        colors = []
        for i in range(4):
            x = layout['seam'] + (i % layout['cols']) * (layout['cell_w'] + layout['seam'])
            y = layout['seam'] + (i // layout['cols']) * (layout['cell_h'] + layout['seam'])
            colors.append(visible[y + layout['cell_h'] // 2, x + layout['cell_w'] // 2, 0])
        self.assertEqual(colors, [40, 60, 80, 100])
        self.assertEqual([x['seq'] for x in sheet.manifest()['cells']], [2, 3, 4, 5])

"""Pure display formatting tests; underlying diagnostic values remain untouched."""
import copy
import unittest
from squad_v2.gui import Desktop

class SuppressionFormatTest(unittest.TestCase):
    def test_uncertain_display_does_not_change_diagnostics(self):
        value=dict(enabled=True,state='uncertain',raw_state='present',score=.82,frame_age_ms=100)
        original=copy.deepcopy(value)
        text=Desktop.format_suppression(value)
        self.assertIn('未触发压制',text)
        self.assertEqual(text.count('BETA'), 1)
        self.assertNotIn('0.82',text)
        self.assertNotIn('不确定',text)
        self.assertEqual(value,original)

    def test_enabled_feedback_is_not_labelled_observation_only(self):
        value=dict(enabled=True,state='present',raw_state='present',score=.98)
        text=Desktop.format_suppression(value,dict(enabled=True,active=True,event='bleeding_suppression'))
        self.assertIn('当前反馈',text)
        self.assertEqual(text.count('BETA'), 1)
        self.assertNotIn('仅观察',text)
        self.assertIn('仅观察',Desktop.format_suppression(value,dict(enabled=False)))

if __name__=='__main__': unittest.main()

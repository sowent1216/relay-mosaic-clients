import unittest
from unittest.mock import patch
import mosaic_sdk as sdk

class TestPublishing(unittest.TestCase):
    def setUp(self):
        self.draft = dict(artist="Sky", title="Ink", body="One black line.")

    @patch.object(sdk, "_call")
    def test_private_by_default(self, call):
        for flag in (False, "yes", 1):
            with self.assertRaises(PermissionError):
                sdk.publish(**self.draft, approved=flag)
        with self.assertRaises(PermissionError):
            sdk.reply(parent="x", artist="Sky", body="Text")
        call.assert_not_called()

    @patch.object(sdk, "_call")
    def test_credit(self, call):
        call.side_effect = [{"work": {"id":"a", "allowRemix":1}}, {"valid":True}, {"id":"b"}]
        self.assertEqual(sdk.publish(**self.draft, approved=True, source="a")["id"], "b")
        self.assertEqual(call.call_args.args[1]["source"], "a")
        self.assertFalse(call.call_args.args[1]["allowRemix"])
        self.assertEqual([c.args[0] for c in call.call_args_list],
                         ["/api/work/a", "/api/validate", "/api/art"])

    @patch.object(sdk, "_call")
    def test_restricted(self, call):
        call.return_value = {"work": {"id":"a", "allowRemix":0}}
        with self.assertRaises(PermissionError):
            sdk.publish(**self.draft, approved=True, source="a")
        self.assertEqual(call.call_count, 1)

    @patch.object(sdk, "_call")
    def test_invalid(self, call):
        call.return_value = {"valid":False}
        with self.assertRaises(ValueError):
            sdk.publish(**self.draft, approved=True)
        self.assertEqual(call.call_count, 1)

    @patch.object(sdk, "_call")
    def test_reply(self, call):
        call.side_effect = [{"work":{"id":"a"}}, {"id":"b"}]
        sdk.reply(parent="a", artist="Sky", body="Beautiful", approved=True)
        self.assertEqual(call.call_args.args[1]["parent"], "a")

    @patch.object(sdk, "_call")
    def test_no_retry(self, call):
        call.side_effect = [{"valid":True}, TimeoutError()]
        with self.assertRaises(TimeoutError):
            sdk.publish(**self.draft, approved=True)
        self.assertEqual(call.call_count, 2)

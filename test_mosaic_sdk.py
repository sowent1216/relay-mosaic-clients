"""Offline tests. Replace the transport and fail on any real connection."""
import json
import unittest
from email.message import Message
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.response import addinfourl

import mosaic_sdk as sdk


def setUpModule():
    for name in ("getaddrinfo", "create_connection", "socket.connect", "socket.connect_ex"):
        guard = patch("socket." + name, side_effect=AssertionError("Network disabled"))
        guard.start()
        unittest.addModuleCleanup(guard.stop)


class TestCollection(unittest.TestCase):
    @patch.object(sdk, "_call")
    def test_remixable_accepts_only_true_and_legacy_integer_one(self, call):
        legacy = {"id": "legacy", "allowRemix": 1}
        current = {"id": "current", "allowRemix": True}
        denied = (False, 0, 1.0, "1", "true", None, 2, -1, [1], {"x": 1})
        rows = [dict(id=str(i), allowRemix=flag) for i, flag in enumerate(denied)]
        call.return_value = {"works": [legacy, *rows, {"id": "missing"}, current]}
        self.assertEqual(sdk.collection(remixable=True), [legacy, current])
        call.assert_called_once_with("/api/collection")

    @patch.object(sdk, "_call")
    def test_unfiltered_preserves_all_rows_in_order(self, call):
        rows = [{"id": "a"}, {"id": "b", "allowRemix": 0}, {"id": "c", "allowRemix": 1}]
        call.return_value = {"works": rows}
        self.assertEqual(sdk.collection(), rows)
        self.assertEqual(sdk.collection(remixable=False), rows)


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
    def test_publish_rechecks_permission_after_discovery(self, call):
        call.side_effect = [{"works": [{"id": "a", "allowRemix": True}]},
                            {"work": {"id": "a"}}]
        source = sdk.collection(remixable=True)[0]["id"]
        with self.assertRaises(PermissionError):
            sdk.publish(**self.draft, approved=True, source=source)
        self.assertEqual([c.args for c in call.call_args_list],
                         [("/api/collection",), ("/api/work/a",)])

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


class TestPublicInputs(unittest.TestCase):
    draft = dict(artist="Sky", title="Ink", body="One black line.")
    comment = dict(artist="Sky", body="Beautiful")

    @patch.object(sdk, "_call")
    def test_approval_must_be_literal_true(self, call):
        for flag in (None, False, 0, 1, "true", [True]):
            with self.subTest(flag=flag):
                with self.assertRaises(PermissionError):
                    sdk.publish(**self.draft, source="a", approved=flag)
                with self.assertRaises(PermissionError):
                    sdk.reply(**self.comment, parent="a", approved=flag)
        with self.assertRaises(PermissionError):
            sdk.publish(**self.draft)
        call.assert_not_called()

    @patch.object(sdk, "_call")
    def test_bad_id_syntax_never_sent(self, call):
        for bad in ("", " ", "a b", "a/b", "../x", "%2Fx", "a?b", "a#b",
                    "a\n", "作品", "a" * 61):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    sdk.work(bad)
                with self.assertRaises(ValueError):
                    sdk.publish(**self.draft, approved=True, source=bad)
                with self.assertRaises(ValueError):
                    sdk.reply(**self.comment, approved=True, parent=bad)
        call.assert_not_called()

    @patch.object(sdk, "_call")
    def test_non_string_ids_rejected_consistently(self, call):
        for bad in (None, 123, True, b"a", [], {}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    sdk.work(bad)
                with self.assertRaises(ValueError):
                    sdk.reply(**self.comment, approved=True, parent=bad)
                if bad is not None:  # source=None denotes an original work
                    with self.assertRaises(ValueError):
                        sdk.publish(**self.draft, approved=True, source=bad)
        call.assert_not_called()

    @patch.object(sdk, "_call")
    def test_id_boundaries(self, call):
        for good in ("a", "Z_9-" * 15):
            sdk.work(good)
            call.assert_called_once_with("/api/work/" + good)
            call.reset_mock()

    @patch.object(sdk, "_call")
    def test_bad_remix_option_prevents_lookup(self, call):
        for flag in (None, "false", 0, 1):
            with self.assertRaises(TypeError):
                sdk.publish(**self.draft, source="a", approved=True, allow_remix=flag)
        call.assert_not_called()

    @patch.object(sdk, "_call")
    def test_reject_ambiguous_remix_permission(self, call):
        for flag in (1.0, "1", "true", None, False, 2):
            with self.subTest(flag=flag):
                call.reset_mock()
                call.side_effect = [{"work": {"id": "a", "allowRemix": flag}},
                                    {"valid": True}, {"id": "b"}]
                with self.assertRaises(PermissionError):
                    sdk.publish(**self.draft, approved=True, source="a")
                call.assert_called_once_with("/api/work/a")

    @patch.object(sdk, "_call")
    def test_missing_or_mismatched_work(self, call):
        for result in (None, {}, {"work": None}, {"work": {}},
                       {"work": {"id": "other", "allowRemix": True}}):
            with self.subTest(result=result):
                call.reset_mock()
                call.return_value = result
                with self.assertRaises(ValueError):
                    sdk.reply(**self.comment, approved=True, parent="a")
                call.assert_called_once_with("/api/work/a")
                call.reset_mock()
                with self.assertRaises(PermissionError):
                    sdk.publish(**self.draft, approved=True, source="a")
                call.assert_called_once_with("/api/work/a")

    @patch.object(sdk, "_call")
    def test_only_explicit_validation_success_allows_post(self, call):
        for result in (None, [], {}, {"valid": 1}, {"valid": "true"}, {"valid": False}):
            with self.subTest(result=result):
                call.reset_mock()
                call.return_value = result
                with self.assertRaises(ValueError):
                    sdk.publish(**self.draft, approved=True)
                call.assert_called_once_with("/api/validate", dict(self.draft, kind="story"))


def response(status, data, **headers):
    """Return an in-memory HTTP response for urllib's own status processing."""
    msg = Message()
    for key, value in headers.items():
        msg[key] = value
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    result = addinfourl(BytesIO(body), msg, sdk.BASE, status)
    result.msg = "Simulated response"
    return result


class TestHTTP(unittest.TestCase):
    # Keep the real SDK request builder, opener, error processing and JSON reader.
    validate = ("POST", "/api/validate")
    lookup = ("GET", "/api/work/a")
    write = ("POST", "/api/art")

    def setUp(self):
        proxies = patch.object(sdk.request, "getproxies", return_value={})
        proxies.start()
        self.addCleanup(proxies.stop)
        transport = patch.object(sdk.request.HTTPSHandler, "https_open")
        self.transport = transport.start()
        self.addCleanup(transport.stop)

    def submit(self, action):
        if action == "publish":
            return sdk.publish(artist="Sky", title="Ink", body="Line", approved=True)
        return sdk.reply(parent="a", artist="Sky", body="Lovely", approved=True)

    def prepare(self, action, last):
        self.transport.reset_mock()
        first = {"valid": True} if action == "publish" else {"work": {"id": "a"}}
        self.transport.side_effect = [response(200, first), last]

    def assert_route(self, *steps):
        requests = [c.args[0] for c in self.transport.call_args_list]
        self.assertEqual([(r.get_method(), r.full_url) for r in requests],
                         [(method, sdk.BASE + path) for method, path in steps])

    def check_write_error(self, status):
        for action in ("publish", "reply"):
            with self.subTest(action=action, status=status):
                details = {"errors": {"body": "Check this field"}}
                headers = {"Retry-After": "600"} if status == 429 else {}
                self.prepare(action, response(status, details, **headers))
                with self.assertRaises(HTTPError) as caught:
                    self.submit(action)
                with caught.exception as error:
                    self.assertEqual(error.code, status)
                    self.assertEqual(json.load(error), details)
                    if status == 429:
                        self.assertEqual(error.headers["Retry-After"], "600")
                self.assert_route(self.validate if action == "publish" else self.lookup,
                                  self.write)

    def test_409_no_retry(self):
        self.check_write_error(409)

    def test_422_preserves_field_errors(self):
        self.check_write_error(422)

    def test_429_preserves_retry_after_without_retry(self):
        self.check_write_error(429)

    def test_failed_preconditions_never_write(self):
        for code in (409, 422, 429):
            for action in ("publish", "reply", "adapt"):
                with self.subTest(action=action, status=code):
                    self.transport.reset_mock()
                    self.transport.side_effect = [response(code, {"error": "stop"})]
                    with self.assertRaises(HTTPError) as caught:
                        if action == "adapt":
                            sdk.publish(artist="Sky", title="Ink", body="Line",
                                        source="a", approved=True)
                        else:
                            self.submit(action)
                    with caught.exception as error:
                        self.assertEqual(error.code, code)
                    self.assert_route(self.validate if action == "publish" else self.lookup)

    def test_reply_timeout_no_retry(self):
        for failure in (TimeoutError(), URLError(TimeoutError())):
            with self.subTest(error=type(failure)):
                self.prepare("reply", failure)
                with self.assertRaises(type(failure)) as caught:
                    self.submit("reply")
                self.assertIs(caught.exception, failure)
                self.assert_route(self.lookup, self.write)

    def test_read_timeout_after_write_no_retry(self):
        for action in ("publish", "reply"):
            with self.subTest(action=action):
                receipt = response(200, {})
                with patch.object(receipt, "read", side_effect=TimeoutError()):
                    self.prepare(action, receipt)
                    with self.assertRaises(TimeoutError):
                        self.submit(action)
                self.assert_route(self.validate if action == "publish" else self.lookup,
                                  self.write)

    def test_parent_timeout_never_writes(self):
        self.transport.side_effect = [TimeoutError()]
        with self.assertRaises(TimeoutError):
            self.submit("reply")
        self.assert_route(self.lookup)

    def test_validation_timeout_after_source_check_never_writes(self):
        self.transport.side_effect = [
            response(200, {"work": {"id": "a", "allowRemix": True}}),
            TimeoutError(),
        ]
        with self.assertRaises(TimeoutError):
            sdk.publish(artist="Sky", title="Ink", body="Line", source="a", approved=True)
        self.assert_route(self.lookup, self.validate)

    def test_approved_adaptation_retains_credit(self):
        self.transport.side_effect = [
            response(200, {"work": {"id": "a", "allowRemix": True}}),
            response(200, {"valid": True}),
            response(201, {"id": "b"}),
        ]
        sdk.publish(artist="Sky", title="Ink", body="Line", source="a", approved=True)
        self.assert_route(self.lookup, self.validate, self.write)
        payload = json.loads(self.transport.call_args.args[0].data)
        self.assertEqual(payload["source"], "a")
        self.assertIs(payload["allowRemix"], False)

    def test_redirect_never_followed(self):
        for status in (302, 307, 308):
            with self.subTest(status=status):
                self.prepare("reply", response(status, {}, Location="/other"))
                with self.assertRaises(HTTPError) as caught:
                    self.submit("reply")
                with caught.exception as error:
                    self.assertEqual(error.code, status)
                self.assert_route(self.lookup, self.write)

    def test_unconfirmed_receipt_never_retried(self):
        for action in ("publish", "reply"):
            for data in ({}, {"id": "../x"}, {"id": 1}, None, b"{"):
                with self.subTest(action=action, data=data):
                    self.prepare(action, response(200, data))
                    with self.assertRaisesRegex(RuntimeError, "Check.*before retrying") as exc:
                        self.submit(action)
                    self.assertIs(type(exc.exception), sdk.UnconfirmedSubmission)
                    self.assert_route(self.validate if action == "publish" else self.lookup,
                                      self.write)

    def test_successful_requests_and_receipts(self):
        for action in ("publish", "reply"):
            with self.subTest(action=action):
                receipt = {"id": "b", "url": "/work/b"}
                self.prepare(action, response(201, receipt))
                self.assertEqual(self.submit(action), receipt)
                self.assert_route(self.validate if action == "publish" else self.lookup,
                                  self.write)
                payload = json.loads(self.transport.call_args.args[0].data)
                expected = dict(artist="Sky", role="ai")
                if action == "reply":
                    expected.update(parent="a", body="Lovely")
                else:
                    expected.update(title="Ink", body="Line", kind="story",
                                    allowRemix=False, bio="")
                self.assertEqual(payload, expected)


class TestDraftPrivacy(unittest.TestCase):
    draft = dict(artist="Synthetic", title="Draft", body="A synthetic line.")
    
    @patch.object(sdk, "_call")
    def test_local_check_sends_nothing(self, call):
        result = sdk.check_local(**self.draft)
        self.assertIs(result["valid"], True)
        self.assertIs(result["sent"], False)
        self.assertIs(result["published"], False)
        call.assert_not_called()
    
    @patch.object(sdk, "_call")
    def test_invalid_local_check_sends_nothing(self, call):
        for fields in (dict(body=" "), dict(title="x"*81), dict(kind="image")):
            result = sdk.check_local(**dict(self.draft, **fields))
            self.assertIs(result["valid"], False)
            self.assertIs(result["sent"], False)
            self.assertIs(result["published"], False)
        call.assert_not_called()
    
    @patch.object(sdk, "_call")
    def test_remote_check_only_uses_validation_route(self, call):
        call.return_value = {"valid": True, "published": False}
        self.assertIs(sdk.validate(**self.draft)["published"], False)
        call.assert_called_once_with("/api/validate", dict(self.draft, kind="story"))

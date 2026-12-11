"""Check the published smoke receipt against the generated tool schemas."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib import error, request

from test_relevance import BOT, CHAT, Response, TOOLS, scenario, trigger, upstream

EXAMPLE = Path(__file__).resolve().parent / "examples" / "smoke-output.json"
REQUIRED = {"create_mia_agent", "get_participants", "send_chat_message", "get_meeting_summary"}
BAD_KEY = "invalid-fixture"
PRIVATE_ERROR = "synthetic-upstream-body"


def example():
    transcript_path = f"/bots/{BOT}/get_transcript"
    cases = [
        ("create_mia_agent", {"agent_name": "Test", "system_prompt": "Listen quietly."}, "POST", "/mia"),
        ("get_participants", {"bot_id": BOT}, "GET", f"/bots/{BOT}/get_participants"),
        ("send_chat_message", {"bot_id": BOT, "message": CHAT}, "POST", f"/bots/{BOT}/send_message"),
        ("get_meeting_summary", {"bot_id": BOT}, "GET", transcript_path),
    ]
    denied = []
    for name, inputs, method, path in cases:
        def rejected(_opener, req, timeout):
            assert (req.full_url, req.get_method()) == ("https://api.meetstream.ai/api/v1" + path, method)
            assert req.get_header("Authorization") == "Token " + BAD_KEY and timeout == 25
            raise error.HTTPError(req.full_url, 401, "fixture", {}, Response(401, {"message": PRIVATE_ERROR}))
        with patch.object(request.OpenerDirector, "open", autospec=True, side_effect=rejected) as http:
            denied.append({"tool": name, **trigger(name, inputs, BAD_KEY)})
        http.assert_called_once()
    with upstream([("GET", transcript_path, None, 422, {"message": PRIVATE_ERROR, "transcript_status": "Failed"})]):
        failed = trigger("get_meeting_summary", {"bot_id": BOT})
    return {
        "mode": "synthetic; no hosted Relevance, MeetStream API, or meeting traffic",
        "success_and_processing": scenario(),
        "invalid_credentials": denied,
        "terminal_processing_failure": {"tool": "get_meeting_summary", **failed},
    }


class CardAcceptance(unittest.TestCase):
    def assert_shape(self, value, schema):
        if "oneOf" in schema:
            matches = 0
            for candidate in schema["oneOf"]:
                try:
                    self.assert_shape(value, candidate)
                    matches += 1
                except AssertionError:
                    pass
            self.assertEqual(matches, 1, (value, schema))
            return
        kind = schema["type"]
        self.assertIs(type(value), {"object": dict, "array": list, "integer": int, "string": str}[kind])
        if "enum" in schema:
            self.assertIn(value, schema["enum"])
        if kind == "string":
            self.assertGreaterEqual(len(value), schema.get("minLength", 0))
        if kind == "object":
            self.assertLessEqual(set(schema["required"]), set(value))
            self.assertLessEqual(set(value), set(schema["properties"]))
            for key, field in value.items():
                self.assert_shape(field, schema["properties"][key])
        if kind == "array":
            for item in value:
                self.assert_shape(item, schema["items"])

    def test_checked_in_smoke_output_replays_and_matches_native_contracts(self):
        actual = example()
        self.assertEqual(json.loads(EXAMPLE.read_text()), actual)
        success = actual["success_and_processing"]
        denied = actual["invalid_credentials"]
        failed = actual["terminal_processing_failure"]
        self.assertLessEqual(REQUIRED, {item["tool"] for item in success})
        self.assertEqual({item["tool"] for item in denied}, REQUIRED)
        self.assertEqual([item["tool"] for item in success].count("send_chat_message"), 1)
        for item in [*success, *denied, failed]:
            with self.subTest(tool=item["tool"], result=item["result"]):
                self.assert_shape({"result": item["result"]}, TOOLS[item["tool"]]["output_schema"])
        for item in denied:
            result = item["result"]
            self.assertEqual((result["code"], result["http_status"]), ("invalid_credentials", 401))
            self.assertIn("meetstream_api_key", result["message"])
        self.assertEqual((failed["result"]["code"], failed["result"]["http_status"]), ("processing_failed", 422))
        self.assertNotIn(BAD_KEY, json.dumps(actual))
        self.assertNotIn(PRIVATE_ERROR, json.dumps(actual))

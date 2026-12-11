"""Verify native Python steps and private Relevance installation."""
from contextlib import contextmanager, redirect_stdout
from io import BytesIO, StringIO
import json
from copy import deepcopy
import sys
import textwrap
import unittest
from unittest.mock import patch
from urllib import error, request

import relevance

BOT = "test-bot-01"
MIA = "test-config-01"
CHAT = "Relevance integration check: please confirm the agenda."
PROJECT = "sandbox-test"
REGION = "f1db6c"
SAMPLE_TRANSCRIPT = [
    {"participant": {"name": "Ari"}, "words": [{"text": "We"}, {"text": "agreed"},
       {"text": "to"}, {"text": "ship"}, {"text": "Friday."}]},
    {"speaker": "Dee", "transcript": "I will update the release checklist."},
]
BUNDLE = relevance.bundle(PROJECT, REGION)
TOOLS = dict(zip(relevance.OPTIONS, BUNDLE["tools"]["updates"]))


class Response(BytesIO):
    def __init__(self, status, data):
        super().__init__(json.dumps(data).encode())
        self.status = status


@contextmanager
def upstream(calls):
    queue = list(calls)
    def open_request(_, req, timeout):
        if not queue:
            raise AssertionError("Unexpected outgoing request")
        method, path, body, status, data = queue.pop(0)
        assert req.full_url == "https://api.meetstream.ai/api/v1" + path, req.full_url
        assert req.get_method() == method and timeout == 25
        assert req.get_header("Authorization") in ("Token fixture-key", "Token invalid-fixture")
        assert (json.loads(req.data) if req.data else None) == body
        if status >= 400:
            raise error.HTTPError(req.full_url, status, "fixture", {}, Response(status, data))
        return Response(status, data)
    with patch.object(request.OpenerDirector, "open", open_request):
        yield
    assert not queue, f"Unused HTTP responses for {len(queue)} requests"


def trigger(name, inputs, token="fixture-key"):
    tool = TOOLS[name]
    step, = tool["transformations"]["steps"]
    source = step["params"]["code"].replace(relevance.SECRET, token)
    namespace = {}
    exec(compile("def native(params):\n" + textwrap.indent(source, "    "), name, "exec"), namespace)
    assert tool["transformations"]["output"] == {"result": "{{meetstream.transformed}}"}
    return {"result": namespace["native"](inputs)}


def scenario():
    agent_input = {"agent_name": "Review assistant", "system_prompt": "Listen quietly during this private test."}
    join_input = {"meeting_link": "https://meet.google.com/aaa-bbbb-ccc", "agent_config_id": MIA, "test_run_id": "run01"}
    mia_body = {"agent_name": agent_input["agent_name"], "mode": "pipeline",
                "model": {"provider": "openai", "model": "gpt-4.1-mini", "key_source": "meetstream", "system_prompt": agent_input["system_prompt"]},
                "voice": {"provider": "openai", "voice_id": "alloy", "key_source": "meetstream"},
                "transcriber": {"provider": "deepgram", "model": "nova-3", "key_source": "meetstream"},
                "agent": {"response_modality": "chat"}}
    join_body = {"meeting_link": join_input["meeting_link"], "agent_config_id": MIA, "bot_name": "Relevance Test",
                 "video_required": False, "deduplication_key": "relevance-test-run01",
                 "recording_config": {"transcript": {"provider": {"meetstream": {}}}}}
    people = [{"deviceId": "test-device", "fullName": "Ari", "humanized_status": "in_meeting"}]
    calls = [
        ("POST", "/mia", mia_body, 201, {"agent_config_id": MIA}),
        ("POST", "/bots/create_bot", join_body, 201, {"bot_id": BOT}),
        ("GET", f"/bots/{BOT}/get_participants", None, 200, people),
        ("POST", f"/bots/{BOT}/send_message", {"message": CHAT}, 200, {"bot_id": BOT, "status": "accepted", "command": "sendmsg"}),
        ("GET", f"/bots/{BOT}/get_transcript", None, 202, {"message": "Transcript is still being processed."}),
        ("GET", f"/bots/{BOT}/get_transcript", None, 200, SAMPLE_TRANSCRIPT),
    ]
    records = []
    def invoke(name, inputs):
        output = trigger(name, inputs)
        records.append({"tool": name, "input": inputs, **output})
        return output["result"]
    with upstream(calls):
        mia = invoke("create_mia_agent", agent_input)
        bot = invoke("join_test_meeting", {**join_input, "agent_config_id": mia["agent_config_id"]})
        ref = {"bot_id": bot["bot_id"]}
        invoke("get_participants", ref)
        invoke("send_chat_message", {**ref, "message": CHAT})
        invoke("get_meeting_summary", ref)
        invoke("get_meeting_summary", ref)
    return records


class NativeTools(unittest.TestCase):
    def test_agent_scenario(self):
        results = scenario()
        self.assertEqual([row["result"]["status"] for row in results], ["created", "requested", "ready", "accepted", "pending", "ready"])
        self.assertEqual(results[2]["result"]["participants"][0]["name"], "Ari")
        self.assertEqual(results[-1]["result"]["summary"], "Ari: We agreed to ship Friday.\nDee: I will update the release checklist.")

    def test_local_cli_uses_meetstream_key_and_same_tool(self):
        from os import environ
        output = StringIO()
        with (patch.dict(environ, {"MEETSTREAM_API_KEY": "fixture-key"}, clear=True),
              patch.object(sys, "argv", ["relevance.py", "local", "get_meeting_summary", "-"]),
              patch.object(sys, "stdin", StringIO(json.dumps({"bot_id": BOT}))),
              redirect_stdout(output),
              upstream([("GET", f"/bots/{BOT}/get_transcript", None, 200, SAMPLE_TRANSCRIPT)])):
            relevance.main()
        self.assertEqual(json.loads(output.getvalue())["status"], "ready")
        self.assertNotIn("fixture-key", output.getvalue())

    def test_hosted_cli_returns_failure_for_a_tool_error(self):
        from os import environ
        output = StringIO()
        result = {"status": "error", "code": "invalid_input", "message": "Missing bot ID."}
        with (patch.dict(environ, {"RELEVANCE_PROJECT": PROJECT, "RELEVANCE_REGION": REGION,
                                  "RELEVANCE_API_KEY": "fixture-key"}, clear=True),
              patch.object(sys, "argv", ["relevance.py", "call", "get_participants", "{}"]),
              patch.object(relevance, "relevance_api", return_value={"output": {"result": result}}),
              redirect_stdout(output), self.assertRaises(SystemExit) as failure):
            relevance.main()
        self.assertEqual(failure.exception.code, 1)
        self.assertEqual(json.loads(output.getvalue()), result)

    def test_relevance_rejects_malformed_credentials_before_http(self):
        with patch.object(relevance, "http_json") as http:
            for key in ("test-value\nsecond-line", "test-value ", "❄"):
                with self.subTest(key_length=len(key)), self.assertRaises(ValueError) as raised:
                    relevance.relevance_api(REGION, PROJECT, key, "agents/upsert", {})
                self.assertNotIn(key, str(raised.exception))
        http.assert_not_called()

    def test_authentication_and_resource_errors(self):
        for status, code in [(401, "invalid_credentials"), (403, "access_denied"), (404, "not_found"),
                             (409, "no_transcript"), (422, "processing_failed"), (429, "rate_limited"), (503, "unavailable")]:
            with self.subTest(status=status), upstream([("GET", f"/bots/{BOT}/get_transcript", None, status, {"message": "private body"})]):
                value = trigger("get_meeting_summary", {"bot_id": BOT}, "invalid-fixture")["result"]
                self.assertEqual((value["code"], value["http_status"]), (code, status))
                self.assertNotIn("private body", str(value))
                self.assertNotIn("invalid-fixture", str(value))

    def test_invalid_inputs_stop_before_http(self):
        with upstream([]):
            self.assertEqual(trigger("get_participants", {"bot_id": BOT}, "")["result"]["code"], "missing_credentials")
            self.assertEqual(trigger("get_participants", {"bot_id": "bad id"})["result"]["code"], "invalid_input")
            self.assertEqual(trigger("send_chat_message", {"bot_id": BOT, "message": "a"*2001})["result"]["code"], "invalid_input")
            self.assertEqual(trigger("join_test_meeting", {"meeting_link": "https://example.com/"})["result"]["code"], "invalid_input")

    def test_summary_handles_empty_and_shape_errors(self):
        for data, wanted in [([], "empty_transcript"), ({"wrong": "structure"}, "unsupported_transcript")]:
            with upstream([("GET", f"/bots/{BOT}/get_transcript", None, 200, data)]):
                self.assertEqual(trigger("get_meeting_summary", {"bot_id": BOT})["result"]["code"], wanted)

    def test_http_202_distinguishes_skipped_transcription_from_processing(self):
        for payload, expected in [
            ({"message": "Transcript is still being processed. Current status: Skipped."}, "transcript_skipped"),
            ({"transcript_status": "Skipped"}, "transcript_skipped"),
            ({"transcript_status": "Processing", "message": "Current status: Processing."}, "summary_pending"),
            ({"message": "A segment was skipped. Current status: Processing."}, "summary_pending"),
        ]:
            with self.subTest(payload=payload), upstream([("GET", f"/bots/{BOT}/get_transcript", None, 202, payload)]):
                result = trigger("get_meeting_summary", {"bot_id": BOT})["result"]
                self.assertEqual(result["code"], expected)
                self.assertEqual(result["status"], "unavailable" if expected == "transcript_skipped" else "pending")

    def test_participants_file_not_uploaded(self):
        with upstream([("GET", f"/bots/{BOT}/get_participants", None, 404, {"message": "Participants file not found for this bot"})]):
            self.assertEqual(trigger("get_participants", {"bot_id": BOT})["result"]["code"], "participants_unavailable")

    def test_chat_acknowledgement(self):
        with upstream([("POST", f"/bots/{BOT}/send_message", {"message": CHAT}, 409, {})]):
            result = trigger("send_chat_message", {"bot_id": BOT, "message": CHAT})
            self.assertEqual(result["result"]["code"], "conflict")

    def test_install_refuses_changed_policy_or_public_access(self):
        for variation in ("chat_policy", "join_missing_policy", "public_agent", "public_tool", "missing_tool_flag", "null_agent", "malformed_binding", "duplicate_binding"):
            with self.subTest(variation=variation):
                state = {}
                def call(path, body=None):
                    if body is not None:
                        state[path] = deepcopy(body)
                        return {}
                    if path.startswith("studios/"):
                        studio = deepcopy(next(t for t in state["studios/bulk_update"]["updates"] if t["studio_id"] in path))
                        if variation == "public_tool":
                            studio["publicly_triggerable"] = True
                        if variation == "missing_tool_flag":
                            del studio["in_marketplace"]
                        return {"studio": studio}
                    agent = deepcopy(state["agents/upsert"])
                    if agent["actions"]:
                        if variation == "null_agent":
                            return {"agent": None}
                        if variation == "malformed_binding":
                            agent["actions"][0]["chain_id"] = []
                        if variation == "duplicate_binding":
                            agent["actions"][0] = agent["actions"][1]
                        for action in agent["actions"]:
                            if variation == "chat_policy" and action["title"].endswith("Send Chat Message"):
                                action["action_behaviour"] = "never-ask"
                            if variation == "join_missing_policy" and action["title"].endswith("Join Test Meeting"):
                                del action["action_behaviour"]
                        if variation == "public_agent":
                            agent["embeddable"] = True
                    return {"agent": agent}
                with self.assertRaises(ValueError):
                    relevance.install(PROJECT, REGION, call)
                self.assertEqual(state.get("agents/upsert", {}).get("actions", []), [])

    def test_install_on_fixture_project_and_read_back(self):
        payloads = {}
        def call(path, body=None):
            if body is not None:
                payloads[path] = body
                return {}
            if path.startswith("studios/"):
                return {"studio": next(t for t in payloads["studios/bulk_update"]["updates"] if t["studio_id"] in path)}
            return {"agent": payloads["agents/upsert"]}
        result = relevance.install(PROJECT, REGION, call)
        self.assertEqual(result["tools"], 5)
        self.assertEqual(result, relevance.install(PROJECT, REGION, call))
        tools = payloads["studios/bulk_update"]["updates"]
        self.assertEqual(len({t["studio_id"] for t in tools}), 5)
        for tool in tools:
            self.assertFalse(tool["public"])
            self.assertNotIn("api_key", tool["params_schema"]["properties"])
            self.assertEqual(tool["transformations"]["steps"][0]["params"]["code"].count(relevance.SECRET), 1)


if __name__ == "__main__":
    unittest.main()

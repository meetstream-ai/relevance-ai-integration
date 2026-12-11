"""Preview the native tools, test them directly with MeetStream, or run them in Relevance AI."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
from uuid import NAMESPACE_URL, uuid5

import meetstream
from meetstream import Problem, http_json

ROOT = Path(__file__).resolve().parent
SECRET = "{{secrets.chains_meetstream_api_key}}"
TOOL_SHARING = {"public": False, "publicly_triggerable": False, "in_marketplace": False}
AGENT_SHARING = {"public": False, "embeddable": False, "in_marketplace": False}


def string(description="", **extra):
    return {"type": "string", **({"description": description} if description else {}), **extra}


def record(properties, optional=()):
    return {"type": "object", "properties": properties, "additionalProperties": False,
            "required": [name for name in properties if name not in optional]}


def array(items):
    return {"type": "array", "items": items}


def state(value):
    return string(enum=[value])


BOT = string("The MeetStream bot ID returned for this meeting.", pattern="^[A-Za-z0-9_-]{1,128}$")
ID = string(minLength=1)
TEXT = string(minLength=1)
ISSUE = record({"status": state("error"), "code": TEXT, "message": TEXT, "http_status": {"type": "integer"}}, ["http_status"])
HIGHLIGHT = record({"speaker": TEXT, "text": TEXT})
OPTIONS = {
    "create_mia_agent": (
        "Create MIA Agent", "Create a MeetStream pipeline agent configuration with chat replies. Save agent_config_id for a later bot launch.",
        record({"agent_name": string("Display name for the saved configuration.", minLength=1),
                "system_prompt": string("Meeting agent instructions.", minLength=1),
                "key_source": string("Provider credentials in MeetStream.", enum=["meetstream", "user"], default="meetstream")}, ["key_source"]),
        [record({"status": state("created"), "agent_config_id": ID})]),
    "join_test_meeting": (
        "Join Test Meeting", "Optional test helper. Launch one MIA bot into the specified private Google Meet with post-call transcription.",
        record({"meeting_link": string("Private Google Meet URL.", format="uri"),
                "agent_config_id": ID, "test_run_id": string("Stable ID for this test. Reuse when retrying the same meeting.", pattern="^[A-Za-z0-9_-]{1,128}$")}),
        [record({"status": state("requested"), "bot_id": ID})]),
    "get_participants": (
        "Get Participants", "Fetch observed participants and their most recent recorded meeting status.",
        record({"bot_id": BOT}), [record({"status": state("ready"), "bot_id": ID,
            "participants": array(record({"id": string(), "name": string(), "meeting_status": string()}))})]),
    "send_chat_message": (
        "Send Chat Message", "Send one explicitly requested message into the specified live meeting. The result is a command acknowledgement.",
        record({"bot_id": BOT, "message": string("Exact message for this meeting's chat.", minLength=1, maxLength=2000)}),
        [record({"status": state("accepted"), "bot_id": ID})]),
    "get_meeting_summary": (
        "Get Meeting Summary", "Fetch the formatted transcript and return a speaker-attributed extractive summary. Report a pending or unavailable state when applicable.",
        record({"bot_id": BOT}), [
            record({"status": state("ready"), "bot_id": ID, "method": state("extractive"),
                    "summary": TEXT, "highlights": array(HIGHLIGHT)}),
            record({"status": string(enum=["pending", "unavailable"]), "bot_id": ID, "code": TEXT, "message": TEXT})]),
}


def owned_id(project, name):
    return str(uuid5(NAMESPACE_URL, f"https://meetstream.ai/relevance-test-kit/v1/{project}/{name}"))


def bundle(project, region):
    runtime = (ROOT / "meetstream.py").read_text()
    tools, actions = [], []
    for slug, (name, description, inputs, outputs) in OPTIONS.items():
        tool_id = owned_id(project, slug)
        code = runtime + f'\nreturn run({slug}, params, "{SECRET}")\n'
        title = "MeetStream • " + name
        tools.append({
            "studio_id": tool_id, "project": project, "version": "latest", **TOOL_SHARING,
            "title": title, "description": description, "prompt_description": description,
            "params_schema": inputs, "output_schema": record({"result": {"oneOf": outputs + [ISSUE]}}),
            "state_mapping": {**{k: "params." + k for k in inputs["properties"]}, "meetstream": "steps.meetstream.output"},
            "transformations": {
                "steps": [{"name": "meetstream", "transformation": "python_code_transformation",
                           "params": {"code": code, "packages": [], "timeout": 60}}],
                "output": {"result": "{{meetstream.transformed}}"},
            },
        })
        actions.append({"chain_id": tool_id, "project": project, "region": region,
                        "title": title, "description": description,
                        "action_behaviour": "always-ask" if slug in {"join_test_meeting", "send_chat_message"} else "never-ask"})
    agent = {"agent_id": owned_id(project, "agent"), "name": "MeetStream Meeting Assistant",
             "system_prompt": (ROOT / "agent-instructions.md").read_text(), "actions": actions,
             "action_behaviour": "always-ask", "partial_update": True, **AGENT_SHARING}
    return {"tools": {"updates": tools}, "agent": agent}


def relevance_api(region, project, key, path, body=None):
    if not re.fullmatch(r"[a-z0-9-]+", region) or not re.fullmatch(r"[A-Za-z0-9_-]+", project):
        raise ValueError("Invalid Relevance project or region.")
    if not meetstream.valid_key(key):
        raise ValueError("RELEVANCE_API_KEY must be a single token without whitespace.")
    status, result = http_json(f"https://api-{region}.stack.tryrelevance.com/latest/{path}",
                               {"Authorization": f"{project}:{key}"}, body)
    if not 200 <= status < 300 or not isinstance(result, dict) or result.get("errors"):
        raise ValueError(f"Relevance API failed at {path} (HTTP {status}). Check the project, region, credentials and tool task logs.")
    return result


def install(project, region, call):
    spec = bundle(project, region)
    call("studios/bulk_update", spec["tools"])
    for tool in spec["tools"]["updates"]:
        stored = call(f"studios/{tool['studio_id']}/get").get("studio", {})
        if stored.get("title") != tool["title"] or any(stored.get(flag) is not False for flag in TOOL_SHARING):
            raise ValueError("Relevance tool read-back did not match the private tool definition.")
    agent = spec["agent"]
    get_agent = f"agents/{agent['agent_id']}/get"
    def read_agent():
        saved = call(get_agent).get("agent")
        if not isinstance(saved, dict):
            raise ValueError("Relevance did not return the installed agent for verification.")
        return saved

    detached = {**agent, "actions": []}
    call("agents/upsert", detached)
    saved = read_agent()
    if any(saved.get(flag) is not False for flag in AGENT_SHARING) or saved.get("actions") != []:
        raise ValueError("Private sharing and an empty tool list could not be verified before attaching tools.")
    try:
        call("agents/upsert", agent)
        saved = read_agent()
        if any(saved.get(flag) is not False for flag in AGENT_SHARING):
            raise ValueError("Agent sharing was not confirmed private.")
        if saved.get("action_behaviour") != "always-ask":
            raise ValueError("The saved agent approval default could not be verified.")
        fields = ("chain_id", "project", "region", "action_behaviour")
        expected = {a["chain_id"]: a for a in agent["actions"]}
        actual = saved.get("actions")
        if not isinstance(actual, list) or len(actual) != len(expected):
            raise ValueError("Relevance did not return the expected number of tool bindings.")
        for action in actual:
            chain_id = action.get("chain_id") if isinstance(action, dict) else None
            binding = expected.pop(chain_id, None) if isinstance(chain_id, str) else None
            if binding is None or any(action.get(key) != binding[key] for key in fields):
                raise ValueError("Tool attachment, sandbox ownership or approval settings did not match the requested agent.")
    except (ValueError, Problem):
        call("agents/upsert", detached)
        if read_agent().get("actions") != []:
            raise ValueError("Could not verify that the agent detached all tools after the install failed.")
        raise
    return {"tools": len(spec["tools"]["updates"]), "agent_id": agent["agent_id"],
            "agent_url": f"https://app.relevanceai.com/agents/{region}/{project}/{agent['agent_id']}/edit/instructions"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser("preview", help="Emit native Relevance private studios and agent JSON. Runs offline.")
    subs.add_parser("install", help="Install private tools and the example agent in the configured Relevance project.")
    call_parser = subs.add_parser("call", help="Trigger an installed tool using its Relevance API.")
    local_parser = subs.add_parser("local", help="Run one tool directly against MeetStream using MEETSTREAM_API_KEY.")
    for tool_parser in (call_parser, local_parser):
        tool_parser.add_argument("tool", choices=OPTIONS)
        tool_parser.add_argument("params", help="JSON object of tool inputs, or - to read JSON from stdin.")
    args = parser.parse_args()
    project, region = os.getenv("RELEVANCE_PROJECT", ""), os.getenv("RELEVANCE_REGION", "")
    if args.command == "preview":
        print(json.dumps(bundle(project or "example-project", region or "example-region"), indent=2))
        return
    if args.command in {"local", "call"}:
        params = json.load(sys.stdin) if args.params == "-" else json.loads(args.params)
        if not isinstance(params, dict):
            raise ValueError("Tool parameters must be a JSON object.")
    if args.command == "local":
        result = meetstream.run(getattr(meetstream, args.tool), params, os.getenv("MEETSTREAM_API_KEY"))
        credential_messages = {
            "missing_credentials": "Set MEETSTREAM_API_KEY to a valid local test credential.",
            "invalid_credentials": "MeetStream rejected MEETSTREAM_API_KEY. Replace the local test credential.",
            "access_denied": "Check MEETSTREAM_API_KEY and confirm the bot belongs to that workspace.",
        }
        if result.get("code") in credential_messages:
            result["message"] = credential_messages[result["code"]]
        print(json.dumps(result, indent=2, ensure_ascii=False))
        if result["status"] == "error":
            raise SystemExit(1)
        return
    key = os.getenv("RELEVANCE_API_KEY")
    if not (project and region and key):
        parser.exit(2, "Set RELEVANCE_PROJECT, RELEVANCE_REGION and RELEVANCE_API_KEY for your sandbox.\n")
    def call(path, body=None):
        return relevance_api(region, project, key, path, body)
    if args.command == "install":
        result = install(project, region, call)
    else:
        tool_id = owned_id(project, args.tool)
        response = call(f"studios/{tool_id}/trigger_limited", {"project": project, "params": params})
        result = response.get("output", {}).get("result")
        if not isinstance(result, dict):
            raise ValueError("Relevance returned no tool result. Inspect the tool run in the sandbox.")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.command == "call" and result.get("status") == "error":
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, Problem) as exc:
        sys.exit(exc.result["message"] if isinstance(exc, Problem) else str(exc))

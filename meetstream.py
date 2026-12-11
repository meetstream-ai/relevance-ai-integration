"""Shared runtime embedded in each private Relevance AI Python tool."""
import json
import re
from urllib import error, request
from urllib.parse import urlsplit

API = "https://api.meetstream.ai/api/v1"
MAX_BYTES = 12 * 1024 * 1024


class Problem(Exception):
    def __init__(self, code, message, http_status=None):
        self.result = {"status": "error", "code": code, "message": message}
        if http_status is not None:
            self.result["http_status"] = http_status


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def http_json(url, headers, body=None):
    if body is not None:
        headers = {**headers, "Content-Type": "application/json"}
    data = None if body is None else json.dumps(body).encode()
    req = request.Request(url, data=data, headers={"Accept": "application/json", **headers})
    opener = request.build_opener(NoRedirect())
    try:
        try:
            response = opener.open(req, timeout=25)
        except error.HTTPError as exc:
            response = exc
        with response:
            payload = response.read(MAX_BYTES + 1)
            if len(payload) > MAX_BYTES:
                raise Problem("response_too_large", "Response exceeds the 12 MiB tool limit.", response.status)
            try:
                parsed = json.loads(payload) if payload else None
            except (ValueError, UnicodeError):
                parsed = None
            return response.status, parsed
    except (OSError, error.URLError) as exc:
        raise Problem("network_error", "The request did not complete. Check the result before repeating a write.") from exc


def text_input(params, name, default=None):
    value = params.get(name, default)
    if not isinstance(value, str) or not value.strip():
        raise Problem("invalid_input", f"Supply a nonempty string for {name}.")
    return value.strip()


def identifier(params, name):
    value = text_input(params, name)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise Problem("invalid_input", f"Supply a valid {name}.")
    return value


def valid_key(value):
    return isinstance(value, str) and re.fullmatch(r"[!-~]+", value) is not None


def api_call(token, path, body=None):
    status, data = http_json(API + path, {"Authorization": "Token " + token}, body)
    if status == 401:
        raise Problem("invalid_credentials", "MeetStream rejected the credential. Replace the project key meetstream_api_key.", status)
    if status == 403:
        raise Problem("access_denied", "MeetStream rejected access. Reconnect meetstream_api_key and check that the bot belongs to that workspace.", status)
    if status == 404 and path.endswith("/get_participants") and isinstance(data, dict):
        if str(data.get("message", "")).lower().startswith("participants file not found"):
            raise Problem("participants_unavailable", "MeetStream has not uploaded the participant file. Confirm admission and check again after the call.", status)
    if not 200 <= status < 300:
        code, message = {
            400: ("bad_request", "Check the tool inputs and provider-key settings in MeetStream."),
            404: ("not_found", "Check the bot ID, artifact availability and retention window."),
            409: ("conflict", "The bot or resource is not in a state that supports this action."),
            422: ("processing_failed", "The transcription failed. Inspect the provider settings before starting a new run."),
            429: ("rate_limited", "MeetStream rate-limited this request. Wait before trying again."),
            503: ("unavailable", "MeetStream is unavailable or the bot command channel is disconnected."),
        }.get(status, ("upstream_error", "MeetStream could not complete the request."))
        if status == 409 and path.endswith("get_transcript"):
            code, message = "no_transcript", "Transcription was disabled or the bot never joined."
        raise Problem(code, message, status)
    return status, data


def create_mia_agent(params, token):
    source = text_input(params, "key_source", "meetstream")
    if source not in ("meetstream", "user"):
        raise Problem("invalid_input", "Choose meetstream or user for key_source.")
    body = {
        "agent_name": text_input(params, "agent_name"),
        "mode": "pipeline",
        "model": {"provider": "openai", "model": "gpt-4.1-mini", "key_source": source,
                  "system_prompt": text_input(params, "system_prompt")},
        "voice": {"provider": "openai", "voice_id": "alloy", "key_source": source},
        "transcriber": {"provider": "deepgram", "model": "nova-3", "key_source": source},
        "agent": {"response_modality": "chat"},
    }
    _, data = api_call(token, "/mia", body)
    return {"status": "created", "agent_config_id": returned_id(data, "agent_config_id")}


def returned_id(data, field):
    value = data.get(field) if isinstance(data, dict) else None
    if not isinstance(value, str) or not value:
        raise Problem("unexpected_response", f"MeetStream did not return {field}. Verify the result before repeating a write.")
    return value


def join_test_meeting(params, token):
    url = text_input(params, "meeting_link")
    host = urlsplit(url)
    if (host.scheme != "https" or host.hostname != "meet.google.com" or host.username or host.password
            or host.port not in (443, None) or not re.fullmatch(r"/[a-z]{3}-[a-z]{4}-[a-z]{3}", host.path)):
        raise Problem("invalid_input", "The test helper takes an HTTPS Google Meet link with a meeting code.")
    body = {
        "meeting_link": url, "agent_config_id": identifier(params, "agent_config_id"),
        "bot_name": "Relevance Test", "video_required": False,
        "deduplication_key": "relevance-test-" + identifier(params, "test_run_id"),
        "recording_config": {"transcript": {"provider": {"meetstream": {}}}},
    }
    _, data = api_call(token, "/bots/create_bot", body)
    return {"status": "requested", "bot_id": returned_id(data, "bot_id")}


def get_participants(params, token):
    bot = identifier(params, "bot_id")
    _, data = api_call(token, f"/bots/{bot}/get_participants")
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise Problem("unexpected_response", "MeetStream returned an unrecognized participant list.")
    people = [{
        "id": str(row.get("deviceId") or ""),
        "name": str(row.get("displayName") or row.get("fullName") or ""),
        "meeting_status": str(row.get("humanized_status") or ""),
    } for row in data]
    return {"status": "ready", "bot_id": bot, "participants": people}


def send_chat_message(params, token):
    bot = identifier(params, "bot_id")
    message = text_input(params, "message")
    if len(message) > 2000:
        raise Problem("invalid_input", "Chat messages may contain up to 2,000 characters after trimming.")
    _, data = api_call(token, f"/bots/{bot}/send_message", {"message": message})
    if not isinstance(data, dict) or data.get("status") != "accepted":
        raise Problem("unexpected_response", "The chat response did not confirm acceptance. Check the meeting before resending.")
    return {"status": "accepted", "bot_id": bot}


def get_meeting_summary(params, token):
    bot = identifier(params, "bot_id")
    status, rows = api_call(token, f"/bots/{bot}/get_transcript")
    if status == 202:
        if isinstance(rows, dict):
            state = rows.get("transcript_status")
            message = rows.get("message")
            if not isinstance(state, str) and isinstance(message, str):
                match = re.search(r"\bcurrent status\s*:\s*(\w+)", message, re.I)
                state = match.group(1) if match else None
            if isinstance(state, str) and state.strip().lower() == "skipped":
                return {"status": "unavailable", "code": "transcript_skipped", "bot_id": bot,
                        "message": "MeetStream skipped transcription. This meeting has no transcript to summarize."}
        return {"status": "pending", "code": "summary_pending", "bot_id": bot,
                "message": "The transcript is processing. Run the summary again after transcription.processed."}
    if not isinstance(rows, list):
        raise Problem("unsupported_transcript", "Expected the formatted participant or segment transcript.")
    sentences = []
    for row in rows:
        if not isinstance(row, dict):
            raise Problem("unsupported_transcript", "A transcript segment had an unrecognized format.")
        person = row.get("participant") or {}
        speaker = person.get("name") if isinstance(person, dict) else None
        speaker = speaker or row.get("speaker") or row.get("speakerName") or "Unknown speaker"
        utterance = row.get("transcript") or row.get("text") or ""
        if not utterance and isinstance(row.get("words"), list):
            utterance = " ".join(w["text"] for w in row["words"] if isinstance(w, dict) and isinstance(w.get("text"), str))
        if not isinstance(utterance, str):
            raise Problem("unsupported_transcript", "A transcript text field had an unrecognized format.")
        for sentence in re.split(r"(?<=[.!?])\s+", utterance.strip()):
            if sentence:
                sentences.append((str(speaker), sentence))
    if not sentences:
        return {"status": "unavailable", "code": "empty_transcript", "bot_id": bot,
                "message": "The transcript contains no spoken text."}

    # ponytail: extract complete source sentences without a second model call.
    # Prefer explicit decision/action language, then restore the original order.
    cues = r"\b(agreed|decided|decision|approved|deadline|owner|action|next step|will|by (?:Monday|Tuesday|Wednesday|Thursday|Friday))\b"
    ranked = sorted(range(len(sentences)), key=lambda i: -len(re.findall(cues, sentences[i][1], re.I)))
    highlights = [{"speaker": sentences[i][0], "text": sentences[i][1][:800]}
                  for i in sorted(ranked[:5])]
    return {"status": "ready", "bot_id": bot, "method": "extractive",
            "summary": "\n".join(f"{h['speaker']}: {h['text']}" for h in highlights),
            "highlights": highlights}


def run(handler, params, token):
    try:
        if isinstance(token, str):
            token = token.strip(" ")
        if not valid_key(token) or token.startswith("{"):
            raise Problem("missing_credentials", "Connect the MeetStream project secret meetstream_api_key.")
        if not isinstance(params, dict):
            raise Problem("invalid_input", "Tool parameters must be a JSON object.")
        return handler(params, token)
    except Problem as exc:
        return exc.result
    except ValueError:
        return {"status": "error", "code": "invalid_input", "message": "A tool input has an invalid value."}

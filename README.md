# Relevance AI Meeting Tools for Live Chat and Summaries

Give a Relevance AI agent five MeetStream tools for joining a private Google Meet, checking attendance, posting a message, and reading a speaker-attributed recap. The installer creates private tool definitions and a private agent in the selected Relevance project. Meeting hosts can follow the [quickstart](quickstart.md).

## Install in a Relevance project

Use Python 3.9 or later. The CLI uses the standard library. Choose a Relevance project that permits API-based tool and agent creation, and a MeetStream account with meeting bots and post-call transcription enabled. Live meetings use the account’s normal usage allowance.

1. In the Relevance project, open **Integrations & API Keys → Custom API Keys**. Store your MeetStream API key under the name `meetstream_api_key`. The generated tool step references `{{secrets.chains_meetstream_api_key}}`.
2. From the same project, obtain its project ID, region and Relevance API key. Export them as `RELEVANCE_PROJECT`, `RELEVANCE_REGION` and `RELEVANCE_API_KEY` through your shell or secret manager. The installer uses the Relevance credential. The hosted tools use the MeetStream credential.
3. Run the commands below from the repository root. Preview prints the generated definitions. Install writes them to the selected project and returns an `agent_url`. Open that URL and share access with the intended operators.

```sh
python3 -B relevance.py preview
python3 -B relevance.py install
```

The installer uses stable IDs within a project, so rerunning it updates the same tools and agent. It reads back sharing settings before attaching tools, then verifies the attached tools and their approval policies. If binding verification fails, it attempts to detach all tools and verifies the result. A failed cleanup needs administrator attention.

## Tool inputs and results

| Tool | Inputs | Result |
| --- | --- | --- |
| Create MIA Agent | Agent name, instructions, optional provider key source | Returns an agent configuration ID for use in a join. The default uses MeetStream-managed provider keys. |
| Join Test Meeting | Private Google Meet link, configuration ID, unique run ID | Requests a bot named **Relevance Test** and returns the meeting-specific bot ID. Reuse the run ID only for a retry of the same join. |
| Get Participants | Bot ID | Returns observed names and their latest meeting status. The roster can become available after the call. |
| Send Chat Message | Bot ID and exact message, up to 2,000 characters | Returns an acknowledgement. Confirm delivery in meeting chat before retrying an uncertain write. |
| Get Meeting Summary | Bot ID | Returns up to five attributed transcript excerpts in meeting order. A missing or skipped transcript produces an unavailable result. |

The hosted agent asks for approval before joining a meeting or sending a chat message. Direct CLI calls execute immediately. To read a summary through an installed tool, replace the placeholder with the bot ID for that meeting.

```sh
python3 -B relevance.py call get_meeting_summary '{"bot_id":"YOUR_BOT_ID"}'
```

A pending summary means transcription is still processing. Request it again after the call. For credential or access errors, verify the project connection and ownership of the bot. If the workspace cannot install agents, an engineer can still test a handler directly with `MEETSTREAM_API_KEY` and the `local` subcommand.

## Validate the integration

The [agent smoke test](examples/agent-smoke-test.md) includes the private meeting and explicit chat action requested for review. The [sample run](examples/smoke-output.json) is reproducible offline and labels fixture results separately from hosted acceptance.

## Development

`meetstream.py` implements the API calls and summary extraction. `relevance.py` embeds those handlers into native Relevance tool definitions and installs the agent with [its instructions](agent-instructions.md). Run the test suite with `python3 -B -m unittest -v`. Tests use synthetic responses and exercise the generated steps, failure handling, and installation checks.

[MeetStream dashboard](https://app.meetstream.ai) · [MeetStream MIA setup](https://docs.meetstream.ai/guides/mia/mia-api-guide) · [Relevance API connections](https://relevanceai.com/docs/get-started/core-concepts/api-integration)

# Validate the Relevance meeting agent

Use a dedicated, private Relevance test project and an opted-in private Google Meet with two synthetic speakers. Do not use a customer call, announce a public install, or paste provider keys into a prompt.

## Understand the four contracts

All four tools use the same Relevance project secret, `meetstream_api_key`. They call `https://api.meetstream.ai/api/v1` with `Authorization: Token <key>`. The Relevance API key authenticates the private installer, not MeetStream. `relevance.py preview` prints each generated input and output schema without using either credential.

| Tool | MeetStream endpoint | What a successful result means |
|---|---|---|
| Create MIA Agent | [Create agent configuration](https://docs.meetstream.ai/guides/mia/mia-api-guide) | `created`, with an agent configuration ID. A bot has not joined yet. |
| Get Participants | `GET /bots/{bot_id}/get_participants` | `ready`, with an observed roster. Retry this read after the call if the participant file is still unavailable. |
| Send Chat Message | `POST /bots/{bot_id}/send_message` | `accepted` acknowledges queueing. The meeting host verifies actual delivery before any retry. |
| Get Meeting Summary | [Get transcript by bot ID](https://docs.meetstream.ai/api-reference/api-endpoints/transcription/get-transcript-by-bot-id) | `ready`, with speaker-attributed source excerpts. This is not a separate native summary API. |

See the [official API schema](https://docs.meetstream.ai/openapi.json), [MeetStream authorization](https://docs.meetstream.ai/api-reference/introduction) and [transcript processing states](https://docs.meetstream.ai/errors/processing-and-bot-failures). Use Join Test Meeting only to give the four tools a test call.

## Run it in the installed Relevance conversation

1. Follow the [private install steps](../README.md#install-in-a-relevance-project). Use the returned agent URL; do not substitute the direct tool CLI for this hosted check.
2. Prompt: “Create a MIA configuration named Review assistant. Listen quietly. Join this private Google Meet, using run ID `review-fixture-01`: [meeting link].” Replace the room link and use a unique run ID for each fresh call. Approve the join in Relevance, then admit **Relevance Test** as the host.
3. Prompt: “Who is in this meeting?” Compare names with the host view; repeat the read after the call if the participant file is pending.
4. Prompt: “Send this exact message to the current meeting once: Relevance integration check: please confirm the agenda.” Confirm the prompt in Relevance. The host verifies one matching chat message, independently of tool acknowledgement.
5. Speak the synthetic source lines: **Ari:** “We agreed to ship Friday.” **Dee:** “I will update the release checklist.” End the call, wait for post-call processing, then ask: “What did Ari and Dee say we agreed to do?” Require both attributed passages from the same bot. A processing response should give a retry cue, a skipped transcript should stop polling, and a failed transcript should indicate the failed run rather than fabricate a recap.
6. Record the UTC time, exact code revision, redacted bot ID, chat confirmation, attributed recap and which credential/processing cases were exercised. If testing invalid credentials in a hosted project, do it only in a disposable test project with no existing connection changes. Never publish keys, meeting URLs or participant-identifying screenshots.

## Run the offline fixture first

```sh
python3 -B -m unittest -v
python3 -B -c 'import json; from test_card_acceptance import example; print(json.dumps(example(), indent=2))'
```

The second command regenerates [the sample output](smoke-output.json) without networking. The suite runs the actual generated Python steps, validates success and error examples against their generated schemas, and proves the synthetic 401s are explained without leaking credential values or provider response text. It covers pending-to-ready and terminal failure as distinct outcomes. This does not install, join, or confirm delivery in any hosted environment.

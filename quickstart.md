# Use the MeetStream assistant in Relevance AI

You can ask the assistant to join a Google Meet and give you a recap. Ask your workspace administrator for the link to **MeetStream Meeting Assistant**. If it hasn’t been installed yet, send them the [setup guide](README.md).

1. **Invite the assistant.** Start a task in the assistant and paste the link to a private Google Meet you host. For example, write “Create a meeting assistant named Planning Notes. Have it listen quietly. Join this meeting using run ID planning-01.” Include your meeting link. Pick a new run ID for each new meeting.
2. **Admit the bot.** Review the join request in Relevance and approve it. In Google Meet, admit **Relevance Test**. Tell participants that the meeting will be transcribed. Keep using the same Relevance conversation so the assistant knows which meeting you mean.
3. **Ask for an action.** For attendance, ask “Who has joined?” For chat, ask “Send this exact message to the meeting: Please confirm the launch date.” Approve the message and check that it appears in Google Meet.
4. **Get the recap.** End the call and ask “What did we decide, and who said it?” The recap uses short passages from the transcript with speaker names. If the transcript is still processing, ask again later.

If the assistant reports that transcription was skipped, that call has no recap. If it reports an access problem, give your workspace administrator the error message and the meeting’s bot ID. Keep API keys out of the conversation.

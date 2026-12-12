status: approved
approved_by: David Bracewell
approved_hash: d68ef44a2e4eb2264c6d12abe6aa94188f8324fb580517b41c223079a9023b3e

# 106-unquoted-direct-speech-coref Resolve "I" in direct speech without quote marks
Depends on: 104-quoted-first-person-speaker-isolation

## User story
As a Lang3s analyst, I want "I" in direct speech written without quote marks to resolve to the speaker, so that headlines, wire copy and transcripts are handled too, while the narrator's own "I" is left alone.

## Acceptance criteria
- [ ] When the reported clause comes before the speech verb, it is direct speech. In `I'm not resigning, Boris Johnson told the BBC.`, `I` resolves to `Boris Johnson`.
- [ ] When the reported clause comes after the speech verb and has no quote marks, it is indirect speech and keeps today's behaviour. In `Boris Johnson said I was wrong.`, `I` does not resolve to `Boris Johnson`.
- [ ] A transcript speaker label at the start of a line names the speaker for the rest of that line. In `JOHNSON: I think we should leave.`, `I` resolves to `JOHNSON`.
- [ ] A transcript label applies only to its own line. In `JOHNSON: I agree.\nSTARMER: I do not.`, the first `I` resolves to `JOHNSON` and the second to `STARMER`.
- [ ] A capitalised word before a colon that is not followed by first-person speech, such as `Note: the vote is tomorrow.`, creates no speaker and no coreference.

## Out of scope
- Speaker diarisation or audio transcripts.
- Free indirect speech or a first-person narrator in fiction.

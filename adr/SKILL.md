---
name: adr
description: Record a settled decision and its rationale from the current conversation in the target project's docs/adr/ directory. Maintain one document per topic. Use only when the user explicitly invokes $adr.
---

# Record a decision

Write only in response to an explicit `$adr` invocation in the current request. Do not record decisions proactively or remind the user to do so. Discussions of the skill, quoted examples, and preview requests do not authorize file writes.

## Choose one decision

- If the user names a topic, handle only that topic. For a bare `$adr`, take the most recent clearly settled decision from the discussion.
- If several decisions could be meant, the choice is still open, or the rationale is missing, ask for the missing information before writing.
- Record only the confirmed choice and reasons. Include trade-offs, rejected alternatives, or conditions for revisiting the decision only when discussed and useful. Omit task lists, the discussion transcript, and speculation.

## Keep one document per topic

Look in `docs/adr/` at the root of the target project. Match by the problem being decided, not by the solution or the language used to describe it. Reuse the same path for the same topic. Compare only the current decision and rationale at the top of the document. A translation or paraphrase is not a new reason.

- **New topic:** Create the directory if needed and write `<topic>.md`. Use a short English topic in lowercase `kebab-case` (letters, digits, and hyphens). Omit pinyin, the chosen solution, an `adr-` prefix, sequence numbers, and dates. Distinguish unrelated topics with the same name by scope.
- **Same decision, no new reasons:** Leave the file untouched.
- **Same decision, new reasons:** Add only the newly confirmed reasons to the body. Keep the existing reasons and date.
- **Changed decision:** Append one concise entry with the previous date, decision, and reasons to the change history at the end. Preserve earlier entries. Update the title, date, and body at the top to explain the new decision and why it changed.

Return the document path in all four cases.

## Write for the project

Use the language the user requests for the document. Otherwise, follow the existing document or project convention, falling back to the user's language for a new record. Preserve existing history and reuse its heading rather than creating a second section in another language.

State the current decision in the title. Put the decision date below it, using the recording date if the decision date is unknown. Explain the rationale in one short paragraph. Add a localized **Change history** section only when the decision first changes.

For example, after switching from SQLite to PostgreSQL, `docs/adr/local-storage.md` might read:

```markdown
# Use PostgreSQL for local storage

2026-12-28

We switched from SQLite to PostgreSQL because collaboration requires concurrent writes.

## Change history

- 2026-10-12: Chose SQLite for offline operation and zero-configuration deployment.
```

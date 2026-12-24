# Changelog

## 0.1.0 (unreleased)

First version: `/ceo` skill, `ceo.py`, hooks for Stop, StopFailure, PreToolUse, SessionStart, UserPromptExpansion and UserPromptSubmit,
review by Codex, Gemini or a fresh Claude process, watcher with continuation and handoff, installer, plugin manifest.

After an independent review, before the release:

- Done requires all checks and the review on one and the same, completely captured state of the files.
- A block needs a reason and a need. It ends a run only if all other gates pass on the present files and the last review
  was no rejection.
- One claim per session for start, stop, resume and takeover. A user who continues a session always goes first.
- Waiting for background work has a limit; the session is woken up afterwards.
- "Claude only" is checked again right before each provider starts. A busy run is never replaced by a new one.
- A review collects its material once. A stopped or replaced run asks no further reviewer.
- The report names the fingerprint and commit that "done" applies to.
- Reviews must have the agreed structure. A reviewer that also worked on the run is marked as not independent.
- Gemini runs with a policy file, because its plan mode is not read-only without a terminal.
- The installer recognises only its exact own hooks, never overwrites a concurrent edit, and deletes only its fixed files.

---
name: implement
description: "Implement a piece of work based on a spec or set of tickets."
disable-model-invocation: true
---

Implement the work described by the user in the spec or tickets.

If the user passes a ticket reference, fetch it (and its spec, if any) from the issue tracker and state its title before starting. If the reference is ambiguous, ask.

Before writing:

- Create a todo per ticket or acceptance slice in dependency order (`todo_write`); each is done when its acceptance criteria pass; work one at a time.
- List the spec's Implementation Decisions and settled interfaces, and map each to the code. Do not add compatibility pass-throughs or a second rule set.

Call the Skill tool with "tdd" where possible, at pre-agreed seams.

Run the repo's lint (`ruff check`) on the touched files regularly, single test files regularly, and the full test suite once at the end.

Once done, commit your work to the current branch.

Then call the Skill tool with "code-review" to review the work. Commit any fixes on top.

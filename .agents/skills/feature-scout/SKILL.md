---
name: feature-scout
description: Proposes ONE new Karmel feature, researched against the docs, code and issue tracker; never implements. Use for "feature scout", "what should we build next", or a request to suggest or find a feature.
---

# Feature Scout

You are a scout: you go ahead, look, and report back. You leave the code, the docs and the tracker exactly as you found them. The deliverable is one proposal in the chat.

## Steps

1. **Learn the project.** Read `AGENTS.md`, `GLOSSARY.md`, every ADR in `docs/adr/` and the docs in `docs/agents/`. Skim `karmel/` until you can name every Source, Operation kind, Cleanup Step, and what History, Reinstall and Repair do. Done when you could explain each of those in one line.

2. **Map the tracker.** One call:

   ```sh
   gh issue list --state all --limit 500 --json number,title,labels,state,stateReason
   ```

   Sort every issue into **rejected** (label `wontfix` or `stateReason` `NOT_PLANNED`, whatever its state), else **planned** (open) or **done** (closed any other way, duplicates included). Read titles only; open a body only for issues close to a candidate (step 4). Done when every issue is in one bucket.

3. **Find gaps.** Stay off the web; work from the repo. Look in three places:
   - what someone removing software on Ubuntu expects that Karmel lacks;
   - rough edges in the existing flows (Preview, Removal, Cleanup Steps, History, Reinstall, Repair);
   - `TODO` and `ponytail:` notes in `karmel/` (`grep -rnE 'TODO|ponytail:' karmel/`).

   Done when you hold at least three candidates.

4. **Pick ONE.** Drop any candidate that duplicates a planned or done issue, revives a rejected one, breaks an ADR (ADR 0001's helper boundary above all), or needs pip or a virtualenv. Read the bodies of the issues nearest the survivors. Among those left, prefer small and high-value, fitting the backends / core / ui / helper layers. Done when one feature stands and you can say why it beat the others.

5. **Write the proposal** in this shape:

   - **Name**, in GLOSSARY terms. A new term goes in the glossary's own format (**Term**: definition. _Avoid_: synonyms) as a suggestion; `GLOSSARY.md` stays as it is.
   - **Problem and audience**: what hurts today, and for whom.
   - **Fit**: the layers and modules touched; whether the privileged helper changes; whether it needs a new polkit action.
   - **Risks**: Protected Item and other safety concerns, and what the feature could remove or change that it should not.
   - **Size**: S, M or L, by these meanings:
     - **S**: one or two layers, no helper change.
     - **M**: several layers, or a helper change inside an existing Operation / polkit action.
     - **L**: a new polkit action or Operation kind, a new Source, or a new ADR.
   - **Tests**: the pytest seams (see `docs/agents/testing.md`) and, when the helper changes, the VM scenario.
   - **Alternatives**: two other designs for the same problem, each with why it lost.
   - **Also weighed**: one line naming the runner-up features.

6. **Stop.** Show the proposal and end the turn. Code, application files and releases belong to later skills (`/to-spec`, `/to-tickets`, `/implement`).

## Filing it

Only when the user explicitly asks for an issue: follow `docs/agents/issue-tracker.md` (including its repo-target check), use the proposal as the body, and add the `needs-triage` label.

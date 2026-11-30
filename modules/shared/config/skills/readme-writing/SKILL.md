---
name: readme-writing
description: Use when writing or editing any README. Keep it high-level and human.
version: 0.1.0
author: Nick Sager
license: MIT
---

# README writing

A README is for a person meeting the code for the first time. It explains what the thing is and how to work with it, at a level that stays true while the code changes underneath it. It is not a retelling of the code.

## Rules

1. **Write for human understanding, not for completeness.** Answer, in order: what this is and why it exists; how it fits with its neighbours; the main steps or flow in plain words; how to run, test and change it. Stop there.
2. **Stay high-level.** Describe behaviour and intent ("the worker stores the request, runs the engine, then stores the result"), not mechanics ("`storeJson` calls `findFile` then `createFile` with `takeoff_artifact`").
3. **Leave out what goes stale.** No call stacks, function-by-function walkthroughs, line numbers, timeout values, retry counts, field lists, or file-by-file inventories. Those live in the code and its doc comments, next to what they describe. Name a file or symbol only when it is the entry point a reader must open next.
4. **Short beats exhaustive.** If a section only restates the code, delete it. Link to the spec, ticket, or doc comment for detail.
5. **Plain language.** Explain any term a newcomer to the repo would not know the first time it appears. No invented labels.
6. **Commands are exact.** The run and test section is the commands a person types, in order, each with one line on when to use it.
7. **Keep it true.** When behaviour a README describes changes, update the README in the same change.

## Check before finishing

Read the README as someone who has never seen the code. If they would learn how the code is written rather than what it does and how to use it, cut until they would not. If a reasonable refactor with no behaviour change would make any sentence false, that sentence is too detailed.

Origin: agreed with a reviewer's note that a README had "way too many impl details that are fragile / prone to change"; keep READMEs "high-level and human-comprehension-centric".

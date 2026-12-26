# AMP solves a ticket of its own repository

**Where this was made:** on the maintainer's machine, not in CI, on 2026-12-26, with AMP at commit `3119a86`, Claude Code 2.1.331 and the model `claude-sonnet-5-5` through `deploy/upstream.sh claude`.

CI does not reproduce this result, so a reader has to trust the maintainer's record. [ADR-0006](../../adr/0006-no-real-credential-on-developer-machine.md#amendment-2026-12-26-the-evidence-of-one-run-from-the-maintainers-machine) allows that for this one run.

Run `20261226T181149Z-7cfdf6867e665788` got the ticket [#128](https://github.com/pmkDev/agent-microbox-platform/issues/128). Its patch is, unchanged, the first commit of [PR #129](https://github.com/pmkDev/agent-microbox-platform/pull/129). What the run showed and what went wrong is in [AMP on AMP](../../own-repository.md#what-the-proof-run-showed), and so is how to repeat it.

| File | What it is |
|---|---|
| [`patch.diff`](patch.diff) | The patch, as the platform handed it out |
| [`checks.jsonl`](checks.jsonl) | The seven checks on that patch: command, result, duration, output |
| [`log.jsonl.gz`](log.jsonl.gz) | The [run log](../../run-interface.md#the-run-log): what the agent and the model told each other, and every program that started in the agent's box, though not [for which tool call](https://github.com/pmkDev/agent-microbox-platform/issues/141). Read it with `gunzip -c log.jsonl.gz` |
| [`events.jsonl`](events.jsonl) | agent-microbox's events: policy, verified image and toolchains, the denials |
| [`summary.json`](summary.json) | How the run ended |
| [`factory-state.json`](factory-state.json) | The [factory state](../../run-interface.md#factory-state): the versions behind the run. Its agent definition names Haiku; `--model` in the task chose Sonnet instead |

## What was left out of the log

Claude Code's own system prompt is Anthropic's text, not AMP's. In three `system_prompt` records (`sequence` 1015, 1016 and 1020) a marker that begins with `[left out of the evidence:` stands in its place and says how many characters it had. Record 1020 keeps its end, with the first budget count. Every other record is as the platform wrote it, the short notices that Claude Code adds along the way included: they carry its budget count.

The log as recorded has the SHA-256 `f70c82cf92c3c398573785250327b7e96dfcd655543d7c7152a4741e807a1272`. It is not published. Neither is `run.json`, the run as the interface shows it: ADR-0006 does not name it, and what matters of it is in the other files.

## Names and addresses in these files

The log holds the maintainer's name and GitHub noreply address, because `AGENTS.md` is in it. The other names, mail addresses and keys are invented ones from AMP's tests, except for `noreply@anthropic.com` in a notice of Claude Code.

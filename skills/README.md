# Agent skills

`money-check` is the daily money check written as an agent skill: a folder with one file, `SKILL.md`, that tells an AI agent when to run the check and how to answer.

## Install it for Claude Code

Copy the folder into your personal skills folder:

```
mkdir -p ~/.claude/skills
cp -r skills/money-check ~/.claude/skills/money-check
```

The skill is then at `~/.claude/skills/money-check/SKILL.md`. Start a new session and ask "do I need to do anything about my money today?".

The check runs in the folder where you cloned this repository. If you start your agent somewhere else, or schedule the check to run by itself, open your copy of `SKILL.md` and write the full path of that folder on the `Folder:` line under "Where it lives".

## Other agents

You do not need the skill. Start your agent in this repository's folder and ask it to run the daily money check. [AGENTS.md](../AGENTS.md) holds the same routine and the same rules, and most coding agents read that file on their own.

## Before you use either

- Connect your banks yourself first (see the README). Never give an agent your SimpleFIN setup token.
- Whatever the agent reads, including the briefing with your balances, is sent to that agent's provider to be processed.
- The check only reads. It never moves money and never signs in to a bank. If an agent offers to do either, say no.

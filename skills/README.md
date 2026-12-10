# Agent skills

Two skills. Each is a folder with a `SKILL.md` that tells an AI agent when to use it and how to answer.

| Skill | What it does | Where it runs |
|---|---|---|
| [`money-look`](money-look/SKILL.md) | reads the bank and card files you give it, with no setup: subscriptions, bills, fees and spending | the Claude app on a phone, claude.ai, the Claude desktop app, a coding agent |
| [`money-check`](money-check/SKILL.md) | the daily money check against your own dashboard: balances, what comes out, what to do today | a coding agent on the computer where you set this project up |

## money-look in the Claude app

[docs/phone.md](../docs/phone.md) is the guide for the person using it. There are two ways in.

**With nothing installed.** Attach your files to a chat and send:

```
Check my money. Clone https://github.com/askmikeai/personal-finance-skill and follow its skills/money-look/SKILL.md on the files I attached.
```

**As a skill in your account.** Build the ZIP and upload it:

```
python3 skills/build_zip.py
```

That writes `dist/money-look.zip`. On claude.ai or in the desktop app, open Customize, then Skills, click +, then Create skill, then Upload a skill, and choose the file. After that, attach your files to any chat and say "check my money".

The ZIP holds `money-look/SKILL.md` and a copy of the program (`fin.py` and `finlib/`) under `money-look/scripts/`, so the skill runs where Claude has no internet access. The build refuses a `SKILL.md` the apps would reject: the name has to match the folder, and the description can be 200 characters at most. The same sources always give the same ZIP. Build it again after changing `fin.py` or anything in `finlib/`.

## Install them for Claude Code

Copy the folders into your personal skills folder:

```
mkdir -p ~/.claude/skills
cp -r skills/money-check ~/.claude/skills/money-check
cp -r skills/money-look ~/.claude/skills/money-look
```

Start a new session and ask "do I need to do anything about my money today?", or point it at some CSV files and ask what you are subscribed to.

`money-check` runs in the folder where you cloned this repository. If you start your agent somewhere else, or schedule the check to run by itself, open your copy of `money-check/SKILL.md` and write the full path of that folder on the `Folder:` line under "Where it lives".

`money-look` copied this way has no program beside it. It uses the `fin.py` in the folder your agent is working in, and otherwise downloads this repository. To give it its own copy, unzip `dist/money-look.zip` into `~/.claude/skills` instead.

## Other agents

You do not need the skills. Start your agent in this repository's folder and ask it to run the daily money check, or to look at your CSV files. [AGENTS.md](../AGENTS.md) holds the same routines and the same rules, and most coding agents read that file on their own.

## Before you use either

- For the daily check, connect your banks yourself first (see the README). Never give an agent your SimpleFIN setup token.
- Whatever the agent reads, including your files and the briefing with your balances, is sent to that agent's provider to be processed.
- Both skills only read. They never move money and never sign in to a bank. If an agent offers to do either, say no.

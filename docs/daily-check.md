# Running the daily check every day

The daily check is two commands, run from the folder where you cloned this repository:

```
python3 fin.py sync
python3 fin.py brief
```

`sync` pulls new transactions and balances from your banks through SimpleFIN. `brief` prints the briefing. Neither one can move money.

Pick one of the three ways below. Once a day is enough: banks update about once a day, and the program stops asking SimpleFIN after 12 requests in a day.

## 1. Let an AI agent run it on a schedule

Use this if you want the answer in plain sentences ("Nothing needs you today. Next: ...") instead of the full briefing.

1. Connect your banks yourself first (README, "Connect your banks with SimpleFIN").
2. In your agent's scheduler, create a task that runs once a day, in this folder, with instructions like these:

   ```
   Run the daily money check in /full/path/to/this/folder.
   Follow AGENTS.md in that folder exactly: run python3 fin.py sync, then python3 fin.py brief,
   and answer in the format it describes. Nobody will be there to answer questions.
   Only read. Do not move money, sign in anywhere, or open data/simplefin_access.
   ```

3. Run it once by hand and read the answer before you rely on it.

If your agent supports skills, install `skills/money-check` (see [skills/README.md](../skills/README.md)) and the task can simply say "run the money-check skill in /full/path/to/this/folder".

Keep in mind that the agent sends what it reads, including your balances, to its provider to be processed.

## 2. Let cron write the briefing to a file

Use this if you want no AI involved. Cron is the scheduler built into macOS and Linux.

1. Find the full path of this folder (`pwd`) and of Python (`which python3`).
2. Make the folder the briefing will go in. It is private and git ignores it:

   ```
   mkdir -p reports
   ```

3. Open your schedule with `crontab -e` and add one line. This one runs at 7:00 every morning. Replace both paths with yours:

   ```
   0 7 * * * cd /full/path/to/this/folder && /usr/bin/python3 fin.py sync > reports/sync.log 2>&1; /usr/bin/python3 fin.py brief > reports/briefing.txt 2>> reports/sync.log
   ```

4. Read `reports/briefing.txt` whenever you like. `reports/sync.log` holds what the sync said, including any message from SimpleFIN.

Good to know:

- The computer has to be on and awake at that time. Cron does not catch up on runs it missed.
- On macOS, cron may be blocked from folders inside Documents, Desktop or Downloads until you allow it in System Settings, Privacy & Security. Keeping this folder somewhere else avoids that.
- Each `brief` marks what it has shown, so "new since the last check" in the file means new since the previous morning. If you also run `brief` by hand during the day, add `--peek` so the next morning's file is not cut short.
- If bank sync is not connected, `sync` says so in `reports/sync.log` and `brief` still runs on the data you imported.

## 3. Run it by hand

```
python3 fin.py sync
python3 fin.py brief
```

Read the lines that start with `WARNING` or `SHORT` first, then "Dated today or tomorrow" in the to-do section. Or skip the terminal and open the dashboard, which syncs by itself when its last sync is more than 6 hours old:

```
python3 fin.py serve
```

Then go to http://127.0.0.1:8765 and look at the Today page.

# Money Check on a phone, with no AI plan (test version)

The dashboard in this repository needs a computer. [The Claude app way](phone.md) needs Claude to run code for you in a chat. This page is for a phone and nothing else: a web page that runs this same program inside the phone's own browser. There is no server behind it and no AI in it.

It is being built in stages. The first was a look at CSV files. This is the second: bank sync. The page says "Test version" until it is ready, and it has not been tried on a real phone yet.

## What it does today

- **Try the demo.** A made-up year of bank and card files, so you can see what it finds.
- **Look at your own files.** Pick the CSV files you downloaded from your bank or card. You get the same page `python3 fin.py look` makes on a computer: subscriptions, bills, fees, charges worth a second look, and spending by month.
- **Read a file another way.** If a file was taken for the wrong kind of account, or its amounts point the wrong way, you set that on the screen and look again.
- **Connect your banks.** With a SimpleFIN account ($1.50 a month, paid to SimpleFIN, and the only cost), the page reads your balances and transactions itself, so there are no files to download. You paste a setup token from SimpleFIN once. The page trades it for a key, lists the accounts SimpleFIN has for you, and asks what each one is: a bank account, a credit card, an investment account, or one not to read. "My money" then shows what is in each account, and the same look as above.
- **Keep the key yourself, or let the phone remember it.** "Remember on this phone" is off unless you switch it on. [Where your data goes](#where-your-data-goes) says what each choice keeps.
- **Forget and erase.** "Key and data" has "Forget the key on this phone" and "Erase everything". Each removes it from the page's own copy, checks that copy, and asks the phone to save the change. It says "forgotten" or "erased" only when the phone reports that the save went through. If the phone refuses, the screen says the key may still be stored on the phone, and what to do: try saving again, or clear this site's data in the browser's settings. Where the browser gave the page no storage on that visit, the page says it can speak for its own memory only.
- **Make a summary for Claude.** After a bank sync, "My money" has "Make a summary for Claude". It writes what the page found as plain text and shows you every word before you copy it. Account numbers and single transactions are never in it. Balances and the names of people you paid are left out unless you tick them. You paste it into a chat yourself, in Claude or any other assistant.
- **Say what it cannot do yet.** What is about to come out of your accounts, what is safe to spend, card due dates and the daily check are not on the phone yet. The first screen and "My money" both say so, and "Continue on your computer" gives this repository's address. Nothing is silently missing.
- **Let you stop it.** If a look is still running after 15 seconds, the page offers "Stop and start over". A rules file with a pattern that never finishes can cause that. It does not offer this while an answer from SimpleFIN may be on its way, because stopping then throws the answer away, and the answer to a setup token is a key that cannot be had twice. That wait ends by itself: with the answer, or when the request gives up (after 60 seconds for a token and 90 for accounts, where the browser accepts such a limit).
- **Run in one tab at a time.** A second tab of the same browser shows a notice and runs nothing. [One tab at a time](#one-tab-at-a-time) says why.

Limits:

- Files: up to 40 at a time, 20 MB for one file and 40 MB for all of them together. Those numbers are a guess at what a phone's memory can hold. They have not been tried on a real phone yet.
- History: the first read of an account asks SimpleFIN for the last 86 days (SimpleFIN keeps about 90). Later reads ask for the last 40, or further back when the page has not been opened for a while.
- Requests: the page stops after 20 requests to SimpleFIN in a day. Each request is counted in the note the page keeps on the phone, and the phone is asked to save the count before the request leaves. That count is a courtesy, not a lock. It belongs to one browser on one phone. A private window starts it at nothing, and so does a reload after "Erase everything". If the phone refuses to save it, the request still goes, and the count stays in the page's memory until a save works. SimpleFIN keeps its own limit, whatever this page counts: it expects 24 requests a day or fewer.
- Time between syncs: the page refuses a sync within ten minutes of the last one, unless an account was just added. The time of the last sync is kept with the history. With Remember off that is the page's memory, so the ten minutes hold for as long as the page stays open, and a reload starts with no history: the accounts are chosen and read again. Banks update about once a day.
- Accounts: only US dollar accounts are read. Once an account is being read, what it is cannot be changed without "Erase everything" and connecting again, because its transactions were filed by that. An account you left out can be added later.

## What is planned

1. Asking the phone to keep what is saved, and a backup file that moves your history to a computer and back.
2. Card due dates, the forecast and the Today list.
3. A way for anyone to check that the published page is built from this code.

These are plans, not promises. No stage has been on a real phone yet: that waits for the page to be published the first time, and it comes before "Test version" is taken off.

## Where your data goes

- **The files you pick stay on your phone.** They are read by the program running in your browser. No part of the page uploads them, and there is no server of ours to upload them to: the page is only files, the way a picture is.
- **They are kept in the page's memory only.** Closing the page forgets them. So does the "Forget these files" button: it removes the files and every copy the look made of them, then checks they are gone. If one is still there it says so, and tells you to close the page. A file's name is shortened to what the page can hold and delete (120 letters, 180 bytes).
- **The page may make requests to two places: the address it was loaded from, where its own files are, and SimpleFIN.** Your browser enforces that, not this code. The rule is the `Content-Security-Policy` line at the top of the page, and `phone/build.py` writes it. For SimpleFIN the rule says `https://*.simplefin.org`, every name under `simplefin.org` and not one server, because a setup token carries the address it is traded at and SimpleFIN chooses that address. The program checks the address again before it asks, and so does the code that sends the request (`finlib/simplefin.py`, `finlib/browser_http.py`).
- **What that rule does not cover.** It stops requests: fetching, images, scripts, styles, frames, forms and sockets. It does not stop a page from opening a link or sending the browser to another address. So the page has a second check of its own (`phone/screen.mjs`): a screen is shown only if every tag on it is one the page's screens use, and a link has to go to the page's own `NOTICE.txt` or to one of the addresses the program itself lists. Those are this repository's address, SimpleFIN's own site, a new chat in Claude, and the cancel pages of well-known services. All of them are written in the code. None comes from a file or from a bank. A link you tap opens apart from the page, in your browser, as on any site. A form has to name the command it is for, and the page stops the browser from sending any form itself.
- **One small note is saved on the phone:** how many times the page was opened there, the date of the last time, how many times it asked SimpleFIN that day, and whether a key was ever used there. Nothing from your files or your banks is in it. It shows whether the phone kept anything from an earlier visit, it is where the day's count of requests is kept, and it decides which box the connect screen offers first: the one for a setup token, or the one for a key you already have. The About screen says what it found, and whether the phone took the page's last save.
- **The summary for Claude goes nowhere by itself.** Tapping Copy puts it on your phone's clipboard, and that is all the page does with it. If you paste it into a chat, it goes to whoever runs that chat, like anything else you type there. For Claude reading your accounts itself, with no copying, see [the connector](claude-connector.md): it is easier and it goes through more hands.
- **The page times itself.** The About screen says how long this visit took to start and how long the last look took. Those two numbers stay in the page's memory. They are not saved and not sent.
- **Nothing is cancelled, paid or changed.** The page only reads.

With bank sync:

- **Your key and your bank data go between your phone and SimpleFIN, and to nobody else.** The page asks SimpleFIN straight from your browser. No server of ours is in between, and nothing about your banks is sent to the address the page was loaded from.
- **What SimpleFIN is sent.** One request trades the setup token, and carries nothing else. Every request after that carries the key as its login and the dates wanted. The page adds nothing more, and no cookie goes with them. As with any web page's request, SimpleFIN also sees which site the page is on, which browser is asking, and your internet address.
- **You sign in to your banks at SimpleFIN, never here.** This page never sees a bank password. A SimpleFIN key lets its holder read balances and transactions. It cannot move money. You can switch a connection off at SimpleFIN whenever you like, and its key stops working.
- **Where the key and the history live is your choice.** "Remember on this phone" is off unless you switch it on.
  - Off: the key and your bank history stay in the page's memory, and closing the page forgets them. Next time you paste the key again, or your phone's passwords fill it in.
  - On: the key, your list of accounts, and the balances and transactions that were read are saved in this browser on your phone, as they are, with no extra encryption. Anyone who can open that browser on your unlocked phone can use them.
  - You can change your mind on the "Key and data" screen.
- **One exception, so that a reload does not lose a key.** A setup token works once. So when SimpleFIN answers with the key, the page keeps it in its own memory, puts a copy where the phone keeps things before it does anything else with it, and asks the phone to save that before it shows "Connected". With Remember off, the phone keeps holding that copy until you say where the key should live: "Remember on this phone", or "I saved it myself. Stop holding it." A reload in between finds the key again. What this does not cover:
  - The page is closed, reloaded or put away by the phone while the request is on its way, or before the phone has saved the key. The token is then used up and the key is gone. The connect screen says to keep the page open. During that wait the page does not offer "Stop and start over", and it asks the browser to check with you before it leaves the page (phones often skip that question). If it happens anyway, switch that connection off at SimpleFIN and make a new token.
  - The browser lets the page save nothing, as some private windows do. So does a browser set to block this site's data: it will not say whether another tab has the page, so the page saves nothing on that visit (see "One tab at a time"). The page says so, and tells you to copy the key before you close it.
  - The phone refuses that one save. The page says so and keeps the key in its memory, with "Copy my key" and "Try saving again" on the screen. The next save that works puts the key on the phone.
  - Something else goes wrong on the page after SimpleFIN has answered, on any screen. The page first asks the phone to save, where it saves at all, then shows "Copy your key now" with the key still in its memory, and does not tell you to reload. Where the phone saves, that screen also offers "Hold it on this phone" ("Try saving again" after a refused save), so that a reload finds the key. Only if Python itself has stopped working can the page not do this: then it says to reload, and a key the phone was not holding is lost.
- **The key is not written on a screen unless you ask.** "Copy my key" hands it to your phone's clipboard, for you to paste into your passwords. Other apps can read a clipboard, so copy something else afterwards. If the browser will not copy, the page says so and adds "Show my key", which puts the key in a box under the button for you to select and copy. The box is made by the page, not by Python, and goes when you leave that screen.
- **The key box is an ordinary password box,** so a phone's password manager can fill it in. Whether an iPhone or an Android phone also offers to save the key from this page has not been tried on a real phone. The sure way is by hand, and the page gives the steps under "Keeping it in your phone's passwords".
- **Safari can erase what a page saved** after about a week without a visit. So keep the key somewhere of your own even with Remember on. If a key is lost, switch that connection off at SimpleFIN and make a new setup token. The history is read again.
- **If the phone refuses a save,** the page shows that in place of the screen it had ready, and gives up nothing it holds in its memory. Until a save works, nobody can know what the phone has. So the screens say both things that may be so: what may be only in the page's memory (a key the phone was meant to hold or remember), and what may still be stored on the phone (a key or history you asked it to forget or erase). "Try saving again" asks the phone once more, and so does every later change. When a save works, the phone has what the page shows, and the screens say so again. The About screen says how the last save went.

What you are trusting:

- **This code, at the address you opened.** Whoever controls the repository the page is published from can change the page. The code is public so that a change can be seen. It cannot be made impossible.
- **Your browser.** At start-up the page makes two requests its rules forbid and one they allow. The two forbidden ones never leave the phone: one is for a few words written into an address, the other for a piece of the page's own memory, and with no rules a browser answers both. If either goes through, the browser is not applying the rules. If nothing goes through at all, the page cannot tell. Either way the first screen and the About screen say so. Looking at files still works then. The code that will talk to a bank (`finlib/browser_http.py`) sends nothing unless the check passed: both forbidden requests refused, the allowed one through.
- **What that check cannot prove.** It shows the requests were refused, not why. A browser can also report that its rules did the refusing, which would be better proof, and the page does not wait for that report: Safari on an iPhone refuses the requests and reports nothing to the part of the page that runs Python (tried in the iPhone Simulator, Safari 26.5).
- **Your phone.** Anyone holding it unlocked can open the page, as with any other.
- **SimpleFIN, if you use bank sync.** It is a separate company, and it holds the connections to your banks. This page is not part of it and cannot speak for it.

### One tab at a time

- **Why.** Each save makes what the phone keeps match the page that saved. Two open tabs would undo each other: one could put back a key the other had just erased.
- **How.** Before it starts Python, the page asks the browser for a lock that one open page of this site can have at a time (`navigator.locks`). A second tab does not get it. It shows one notice, runs nothing, and takes no key, token or file. The notice says to use the other tab, or to close it and tap "Try again".
- **When the first tab goes.** The browser takes the lock back by itself when that tab is closed or reloaded, or when its page is thrown away. A page the browser puts away whole, to bring back on Back, stops its Python and lets the lock go, and starts over if it is brought back.
- **A tab the phone has frozen** in the background still has the lock, because it comes back as it was. The second tab then shows the notice until the frozen one is closed or thrown out of memory.
- **A browser without such locks** is told what any browser too old for the page is told: it cannot run the page.
- **A browser that will not say** whether another tab has the lock, or has not said within five seconds, still runs the page, but keeps nothing on the phone on that visit. A browser set to block this site's data refuses in this way. The page then opens no storage at all, so it can neither read what an earlier visit saved nor undo what another tab saved, and its screens say so. If the browser grants the lock later than that, the page lets it go at once.
- **What it does not keep apart.** Two different browsers on one phone, or a private window and an ordinary one, do not share what the page saves. So they have nothing of each other's to undo, and each keeps its own count of requests.

## How it works

- [Pyodide](https://pyodide.org) is Python built to run in a browser. The page loads it from its own address, never from another site.
- The page then loads `finlib/`, the same code the computer version runs, and asks it for each screen. The words on those screens are made in Python (`finlib/phone_page.py`), so they are tested like the rest of the program. A few short notices are made by the page itself (`phone/app.js`), for when Python is not there to make them or has not been asked yet: the page could not start, did not finish loading, was opened inside another page, is already open in another tab, was put away by the browser, stopped itself, is working slowly, is still waiting for SimpleFIN, would not copy the key (with "Show my key"), the files picked are missing, too many, too large or could not be opened, or something went wrong and Python could not say what to show. The page sets them as text, never as HTML, so a file's name in one is shown as plain words.
- Bank sync is the computer version's own code (`finlib/simplefin.py`): trading the token, asking for accounts, filing transactions, pairing card payments. On a computer it makes its requests with Python's network code. A browser has none of that, so there the requests go out through the browser's own (`finlib/browser_http.py`), which forwards the login and nothing else, and refuses unless the page found its rules on.
- On a computer you write a file listing your accounts, and say which SimpleFIN account is which. On the phone there is no such file: each account SimpleFIN lists becomes one of yours when you say what it is (`finlib/accounts_setup.py`).
- The look at synced accounts works on a copy of the saved history, because a look marks the card payments it finds as it goes (`look.from_synced`).
- Python runs in a background worker so the screen stays smooth. The worker is started in a way that puts it under the same rules as the page (`phone/app.js` says how).
- Anything from a file or from a bank that is shown on screen is escaped first, and the page's rules forbid scripts written into the page. So neither a bank file nor an account's name can run code.
- Every screen Python makes then passes through one door (`phone/screen.mjs`) before it is shown. It is read apart from the page, and if it holds a tag or attribute that no screen of this page uses, none of it is shown. That is for the day the escaping misses something.
- A box to type in has to be one of six the door knows by name, each with its kind fixed. So the key box is always a password box, and no screen can arrive with a key already written in it.

## Try it on your own computer

```
npm ci --ignore-scripts
python3 tests/phone_fixture.py --port 8767
```

Then open http://localhost:8767/ in a browser. `npm ci` fetches Pyodide (about 14 MB) and the Playwright test library, which are only needed to build and test the page. The computer version of this program still needs nothing but Python.

Bank sync from that local page asks the real SimpleFIN, as the published page does. To try it with no account of your own, SimpleFIN's developer page gives a setup token for a made-up demo bank.

## Building and publishing it

```
python3 phone/build.py --origin https://NAME.github.io
```

writes the page into `dist/phone/`. It needs the address the page will be served from, because the page's rules name that address.

- The Pyodide files are copied from `node_modules/` only if each one matches its fingerprint in `phone/pyodide.lock.json`. A file that differs stops the build.
- The same code and the same options build the same bytes: the build fixes the order, dates, line endings and file attributes it writes, and compresses nothing. A test builds the program's zip file the way Python does on Windows and the way it does elsewhere, and compares the two. `build.json` in the output lists the fingerprint of every file.
- `build.json` also names the commit that was built. A build by hand ships the folder as it is, so the name gets `-changed` after it when a file was changed or added. With `--exact` the build stops instead. The build does not take git's word for that: it compares every file that goes into the page with the commit's own copy, so a change git was told to overlook counts too. Only the kind of line ending is let pass, because Windows checks files out with its own and the page is built with one kind either way.
- `.github/workflows/pages.yml` publishes the page with GitHub Pages on every push to `main`. It first runs the tests below, in Chrome's engine and Safari's, on Linux and on a Mac. Only then does a separate machine build the page with `--exact` and hand it over. For that, the repository's Pages setting has to be "GitHub Actions".
- **Check one setting by hand.** The workflow starts only when `main` changes. A copy of it on another branch could say otherwise, so what keeps other branches from publishing is a setting: under Settings, Environments, `github-pages`, "Deployment branches" has to list `main` and nothing else. No test here can see that setting.
- **Give the page an address of its own.** Pages at the same address can read each other's saved data and can change each other's screens, and the page's rules accept any script served from its own address. On GitHub Pages that means an account or organization that publishes nothing else.

## Tests

```
python3 -m unittest tests.test_phone tests.test_accounts_setup tests.test_browser_http tests.test_phone_build
node --test tests/phone_pyodide.test.mjs
node --test tests/phone_worker.test.mjs
npx playwright install chromium webkit
npm run test:phone
npm run test:phone:live
```

- The first line tests the Python side: every command, every screen, the build, the publishing workflow's promises, and the code that sends bank requests through the browser. Bank sync runs against a made-up SimpleFIN (`tests/phone_bank.py`): a token is traded with one request and never a second, the new key is held before anything else can fail, what is saved where with Remember off and on, a page closed halfway, forgetting and erasing, and a bank whose account names are written as code. A stand-in for the phone that can refuse a save checks what each screen then says, that a key is never given up, and that each request is in the phone's count before it leaves. Another makes every step after the token is used fail in turn, and checks the key can still be copied.
- The second runs the program inside the real Pyodide. It checks that thirteen steps make the same screens there, to the byte, as ordinary Python does on a computer: the first screen, the demo, a look at picked files, reading them another way, forgetting them, files that cannot be read, and the About screen. It also picks files with very long names, and checks they are gone once the page says they are forgotten.
  - It also runs bank sync there, nineteen steps from connecting to erasing, with a stand-in for the browser's network. Among them are the count taken before the token is sent, and a save the phone refuses. The screens must match ordinary Python's, and SimpleFIN must be sent the login and nothing else: one request for the token and three for the accounts.
- The third loads the page's worker (`phone/worker.mjs`) as it is, with a stand-in for its engine, and checks its part in saving: the count is saved before a command that may ask SimpleFIN, a refused save is told to the program, the start says whether the page made sure it is the only open tab, and a failure outside the program saves first and then asks the program what to show.
- `test:phone` opens the page at phone size in Chrome's engine and in Safari's. It picks made-up files, including one whose name and payee are written as code, and a rules file whose pattern never finishes.
  - **Requests.** It tries sixteen ways of sending something to another server, from the screen's side and from the worker: fetch, XMLHttpRequest, a beacon, an image, a script, a style sheet, a font, a frame, a form, a socket, an event stream and a script import. It checks that nothing arrives, then tries the same on a copy of the page with its rules taken out, where all sixteen do arrive. So the check can fail.
  - **The start-up check.** It serves the page with rules that let one of the two forbidden requests through, and checks the page then says its rules are not on. It also makes the allowed request fail, and checks the page says it could not tell.
  - **What is saved.** With files picked, and again at the end, it reads everything the page has saved on the phone and checks it is the count of visits and nothing from a file.
  - **What the rules cannot stop.** It puts a tag that sends the browser to another address straight onto the page, and the browser goes. Then it hands the page screens holding that tag, and dozens of other things no screen uses, and checks the page shows none of them. On the copy without rules it also checks that reading such a screen fetches nothing, and that a form naming no command is not sent by the browser.
  - **Bank sync.** The test answers the page's requests to SimpleFIN's address itself, from a made-up bank, so the page and the program run as they are and nothing leaves the computer. It checks that a token is traded once and not tried again when SimpleFIN is down, which requests are made and what they carry, exactly which files are on the phone with Remember off and with it on, that a reload finds a held key, that the key is on no screen, that "Copy my key" hands over the key, forgetting and erasing. When the browser will not copy, it checks the page says so, that the key appears only after "Show my key", in a box that cannot be changed, and that "Hide my key" takes it away. It holds back the answer to a token for longer than 15 seconds, and checks that the phone has counted the request before SimpleFIN has seen it, that no way to stop is offered, and that the key arrives. It makes the phone refuse saves, and checks that the page says so, that a key the phone still has is not called forgotten or erased, and that a key which arrived in the meantime is put on the phone by the next save that works. On a copy of the page whose rules are off, commands posted straight to the worker reach SimpleFIN zero times.
  - **One tab at a time.** It opens the page in a second and a third tab of one browser, and checks that each shows the notice, starts no Python, has no box to type in and changes nothing that is saved. Then the first tab is closed and the second starts from what the phone has. It also reloads the tab that has the page, puts a page away and brings it back (with events the test makes up), opens two tabs at the same moment, and takes the locks away from a browser. In Chrome's engine it freezes the tab that has the page, the way a phone freezes a tab in the background, and checks that another tab is still turned away. It makes the browser refuse the lock, never answer, and answer late. Each time it checks that the page still runs and says it is keeping nothing. A page refused the lock must neither read nor change what another tab saved, one never answered must open no storage at all, and one answered late must let the lock go so that the next tab gets it. In Chrome's engine it also opens the page in a browser set to block site data. And it checks that a page which could not start lets the lock go, so that another tab can run.
  - `FINANCE_PHONE_PARTS` runs one part alone: `page`, `bank` or `tabs`.
  - Not tried: WebRTC, DNS look-ups, and a script the page itself would have to run to open a window or change its address. The page's own code does none of those.
- `test:phone:live` is the only test that talks to an outside service: SimpleFIN's made-up demo bank, from both engines. It does the round trip on a bare test page, then goes through the page's own screens: connect with a demo token, choose the accounts, read them, forget the key, and try the used token again. Last it opens a copy of the page that drives itself: it connects with a demo token, reloads, reads the accounts, switches Remember on, reloads, erases everything, reloads once more, and writes what it found at the bottom of the screen. That copy exists for browsers no test tool can steer, such as Safari in Apple's iPhone Simulator: with the local page running as described above, open `http://localhost:8767/personal-finance-skill-drive/` there and read the last line. It is test code only, and it is never part of the published page. All of this is run by hand, not on every change.

Set `FINANCE_TEST_PYTHON=python3` if your computer has no `python` command.

## What has not been tried yet

- **A real phone.** The page has run in Chrome's engine, in Safari's, and in Safari inside Apple's iPhone Simulator on a Mac. How fast it starts on a real phone, and whether a phone's memory is enough, are still open.
- **A real person's accounts on a phone.** Bank sync has been run against a made-up bank and against SimpleFIN's demo bank, in Chrome's engine, in Safari's, and in Safari inside the iPhone Simulator, where the page drove itself (see Tests). No real account has been read on a phone.
- **A phone's password manager** offering to save the key, and filling it in.
- **Copying the key on a real iPhone.** A browser only lets a page copy right after a tap, and the key has to be fetched first. The page is written for that. In the tests it works in Chrome's engine, where the test reads the clipboard back. Safari's engine accepts the copy, but a test cannot read the clipboard back there.
- **Safari keeping what was saved** from one week to the next.
- **One tab at a time on a real phone.** The browser's lock has been tried in Chrome's engine and in Safari's, on a computer. What a real iPhone or Android phone does with the lock of a tab it has frozen, or thrown out of memory, has not been tried. Nor has a browser really putting the page away and bringing it back: the tests make up those events.
- **A request to SimpleFIN that never answers.** The page sets a time limit on each request and waits for it. Whether every phone browser keeps to that limit has not been tried.
- **Known limits, not changed yet.**
  - The day the page counts requests for is the day it was opened. Left open past midnight, it goes on counting them as the day before until it is reloaded, so it stops sooner than it needs to, never later.
  - A sync also stops at the computer version's own limit of 12 requests a day (`finlib/simplefin.py`), which is counted with the bank history. That comes before the page's own 20. With Remember off that count is in the page's memory, so a reload starts it again, while the page's 20 still holds.
  - A phone that opens its storage and then refuses every save never gets to the list of accounts. Each try reads the accounts from SimpleFIN, which spends a request, and then shows the screen saying the phone did not take the save. Copy the key there, then clear this site's data in the browser's settings or use another browser.
  - There is no way to stop a sync while it runs. A sync sends its requests one after another, and the page does not offer to stop while an answer may be on its way.
- **Any Android phone.**

## What it never does

- It never moves money, pays a bill or cancels anything.
- It never asks for a bank password. SimpleFIN is the only way it reaches a bank, and a SimpleFIN key can read accounts but cannot move money.
- It is bookkeeping, not financial advice.
- It is not affiliated with SimpleFIN or any bank.

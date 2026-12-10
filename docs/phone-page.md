# Money Check on a phone, with no AI plan (test version)

The dashboard in this repository needs a computer. [The Claude app way](phone.md) needs Claude to run code for you in a chat. This page is for a phone and nothing else: a web page that runs this same program inside the phone's own browser. There is no server behind it and no AI in it.

It is being built in stages, and this is the first one. The page says "Test version" until it is ready.

## What it does today

- **Try the demo.** A made-up year of bank and card files, so you can see what it finds.
- **Look at your own files.** Pick the CSV files you downloaded from your bank or card. You get the same page `python3 fin.py look` makes on a computer: subscriptions, bills, fees, charges worth a second look, and spending by month.
- **Read a file another way.** If a file was taken for the wrong kind of account, or its amounts point the wrong way, you set that on the screen and look again.
- **Say what it cannot do yet.** Bank sync, balances, what is due and the daily check are not on the phone yet. The first screen says so, and its "Continue on your computer" button gives this repository's address. Nothing is silently missing.
- **Let you stop it.** If a look is still running after 15 seconds, the page offers "Stop and start over". A rules file with a pattern that never finishes can cause that.

Limits: up to 40 files at a time, 20 MB for one file and 40 MB for all of them together. Those numbers are a guess at what a phone's memory can hold. They have not been tried on a real phone yet.

## What is planned

1. Bank sync with SimpleFIN, so there are no files to download. SimpleFIN costs $1.50 a month, paid to SimpleFIN. That would be the only cost.
2. Keeping your history on the phone, and a backup file that moves it to a computer and back.
3. Card due dates, the forecast and the Today list.
4. A way for anyone to check that the published page is built from this code.

These are plans, not promises. Each one is tested on a real phone before the next starts.

## Where your data goes

- **The files you pick stay on your phone.** They are read by the program running in your browser. No part of the page uploads them, and there is no server of ours to upload them to: the page is only files, the way a picture is.
- **They are kept in the page's memory only.** Closing the page forgets them. So does the "Forget these files" button.
- **The page may make requests to the address it was loaded from, where its own files are, and to nowhere else.** Your browser enforces that, not this code. The rule is the `Content-Security-Policy` line at the top of the page, and `phone/build.py` writes it. In this version the rule does not let the page reach SimpleFIN either. That is added when bank sync is.
- **What that rule does not cover.** It stops requests: fetching, images, scripts, styles, frames, forms and sockets. It does not stop a page from opening a link or sending the browser to another address. So the page has a second check of its own (`phone/screen.mjs`): a screen is shown only if every tag on it is one the page's screens use, and a link has to be one of the addresses the program itself lists. Those are this repository's address and the cancel pages of well-known services, from a table in the code, never from a file. A link you tap opens apart from the page, in your browser, as on any site.
- **One small note is saved on the phone:** how many times the page was opened there, and the date of the last time. Nothing from your files is in it. It is there to show whether saving works in your browser, which the later stages need. The About screen says what it found.
- **The page times itself.** The About screen says how long this visit took to start and how long the last look took. Those two numbers stay in the page's memory. They are not saved and not sent.
- **Nothing is cancelled, paid or changed.** The page only reads.

What you are trusting:

- **This code, at the address you opened.** Whoever controls the repository the page is published from can change the page. The code is public so that a change can be seen. It cannot be made impossible.
- **Your browser.** At start-up the page makes one request its rules forbid and one they allow. If the forbidden one goes through, the browser is not applying the rules. If neither goes through, the page cannot tell. Either way the first screen and the About screen say so. Looking at files still works then. The code that will talk to a bank (`finlib/browser_http.py`) sends nothing unless the check passed: the forbidden request refused, the allowed one through.
- **Your phone.** Anyone holding it unlocked can open the page, as with any other.

## How it works

- [Pyodide](https://pyodide.org) is Python built to run in a browser. The page loads it from its own address, never from another site.
- The page then loads `finlib/`, the same code the computer version runs, and asks it for each screen. The words on every screen are made in Python (`finlib/phone_page.py`), so they are tested like the rest of the program.
- Python runs in a background worker so the screen stays smooth. The worker is started in a way that puts it under the same rules as the page (`phone/app.js` says how).
- Anything from a file that is shown on screen is escaped first, and the page's rules forbid scripts written into the page, so a bank file cannot run code.
- Every screen then passes through one door (`phone/screen.mjs`) before it is shown. It is read apart from the page, and if it holds a tag or attribute that no screen of this page uses, none of it is shown. That is for the day the escaping misses something.

## Try it on your own computer

```
npm ci --ignore-scripts
python3 tests/phone_fixture.py --port 8767
```

Then open http://localhost:8767/ in a browser. `npm ci` fetches Pyodide (about 14 MB) and the Playwright test library, which are only needed to build and test the page. The computer version of this program still needs nothing but Python.

## Building and publishing it

```
python3 phone/build.py --origin https://NAME.github.io
```

writes the page into `dist/phone/`. It needs the address the page will be served from, because the page's rules name that address.

- The Pyodide files are copied from `node_modules/` only if each one matches its fingerprint in `phone/pyodide.lock.json`. A file that differs stops the build.
- The same code and the same options build the same bytes: the build fixes the order, dates, line endings and file attributes it writes, and compresses nothing. A test builds the program's zip file the way Python does on Windows and the way it does elsewhere, and compares the two. `build.json` in the output lists the fingerprint of every file.
- `build.json` also names the commit that was built. A build by hand ships the folder as it is, so the name gets `-changed` after it when a file was changed or added. With `--exact` the build stops instead.
- `.github/workflows/pages.yml` publishes the page with GitHub Pages on every push to `main`. It first runs the tests below, in Chrome's engine and Safari's, on Linux and on a Mac. Only then does a separate machine build the page with `--exact` and hand it over. For that, the repository's Pages setting has to be "GitHub Actions".
- **Give the page an address of its own.** Pages at the same address can read each other's saved data and can change each other's screens, and the page's rules accept any script served from its own address. On GitHub Pages that means an account or organization that publishes nothing else.

## Tests

```
python3 -m unittest tests.test_phone tests.test_browser_http tests.test_phone_build
node --test tests/phone_pyodide.test.mjs
npx playwright install chromium webkit
npm run test:phone
npm run test:phone:live
```

- The first line tests the Python side: every command, every screen, the build, the publishing workflow's promises, and the code that will send bank requests through the browser.
- The second runs the program inside the real Pyodide and checks that it makes the same screens, to the byte, as ordinary Python does on a computer.
- `test:phone` opens the page at phone size in Chrome's engine and in Safari's. It picks made-up files, including one whose name and payee are written as code, and a rules file whose pattern never finishes.
  - **Requests.** It tries sixteen ways of sending something to another server, from the screen's side and from the worker: fetch, XMLHttpRequest, a beacon, an image, a script, a style sheet, a font, a frame, a form, a socket, an event stream and a script import. It checks that nothing arrives, then tries the same on a copy of the page with its rules taken out, where all sixteen do arrive. So the check can fail.
  - **What the rules cannot stop.** It puts a tag that sends the browser to another address straight onto the page, and the browser goes. Then it hands the page screens holding that tag, and dozens of other things no screen uses, and checks the page shows none of them.
  - Not tried: WebRTC, DNS look-ups, and a script the page itself would have to run to open a window or change its address. The page's own code does none of those.
- `test:phone:live` is the only test that talks to an outside service: it connects to SimpleFIN's made-up demo bank from both engines, on a test page whose rules allow SimpleFIN. It is run by hand, not on every change.

Set `FINANCE_TEST_PYTHON=python3` if your computer has no `python` command.

## What it never does

- It never moves money, pays a bill or cancels anything.
- It never asks for a bank password. SimpleFIN, in a later stage, is the only way it will reach a bank, and a SimpleFIN key can read accounts but cannot move money.
- It is bookkeeping, not financial advice.
- It is not affiliated with SimpleFIN or any bank.

# Money Check inside the Claude app, on the free plan (test version)

This is the way to ask Claude about your real accounts from your phone without paying for a Claude plan. You add Money Check to Claude once as a **connector**, with your SimpleFIN key. After that you say "Check my money" in the Claude app and Claude reads your accounts through it.

SimpleFIN is the only cost: $1.50 a month, paid to SimpleFIN.

It is a test version. It has been tried with real accounts in Claude on the web and in the iPhone Claude app (December 11, 2026), on a paid Claude account. **It has not been tried on a free Claude account yet.**

It is for a personal Claude account: Free, Pro or Max. **Do not add it on a Team or Enterprise plan.** There an Owner adds a connector for the whole organization, and Anthropic's page says "everyone in the organization uses that credential". One person's bank key would then be used for every member's requests.

## Why a connector

Claude's free plan gives you one place to keep a key: a custom connector. Anthropic's page says "On the Free plan, you can add one custom connector" ([Add a connector that isn't in the directory](https://claude.com/docs/connectors/custom/add-unlisted)). The same page says a fixed key can be saved with it on every plan, free included: Claude stores the key, does not show it again, and sends it with each request to the connector's server. Once added, a connector can be used in chats on the web, on a computer and in the phone app ([Get started with connectors](https://claude.com/docs/connectors/getting-started)).

Nothing else on the free plan can do it. A chat cannot reach SimpleFIN and has nowhere to keep a key, and a page Claude makes cannot ask an outside site.

A connector needs a small server that is always on, because Claude's own computers make the request, not your phone. `finlib/connector.py` is that server.

## Where your data goes

Read this before you use anyone's copy, including ours.

- **Claude keeps your key.** It is saved in the connector's settings on your Claude account, at Anthropic. Claude does not show it again.
- **The connector's server sees your key and what your banks send,** every time Claude checks your money. Whoever runs the copy you use could change it to keep them. The setup page names who runs it and the version of this code it was built from. **Use a copy only if you trust who runs it,** or run your own (below).
- **It keeps what your banks sent for up to 10 minutes, in memory only.** So that a follow-up question ("what did I spend at Trader Joe's?", "can I afford $200 on Friday?") doesn't ask your banks again, the running server keeps your last read in its memory, filed under a scramble of your key that only that running copy can make. It is never written to a disk, a database or a log, a request with another key cannot reach it, and after 10 minutes it is let go. A copy that has restarted has nothing. Your key itself is not kept.
- **While it answers,** what your banks sent sits in a working folder in the server's temporary storage, and the folder is removed before the answer goes out. Your key is never written to that folder.
- **One exception:** if the host stops the server halfway through a request, that working folder is left behind with your bank data in it (not your key). The next request of any kind that arrives more than five minutes later removes it, and so does the host when it recycles the machine. Until then it is on the host's disk.
- **The key is sent to one address only:** SimpleFIN's bridge, `beta-bridge.simplefin.org`, over `https`. The code checks that address before every request, whatever made the request, and does not follow a redirect from there to anywhere, SimpleFIN's other sites included. A setup token made for any other address is not sent at all.
- **The answer goes into your chat.** Claude gets a summary in plain text: your accounts and balances, subscriptions, bills, fees and spending totals. That text is then part of your conversation at Anthropic, like anything else you say to Claude.
- **What the summary leaves out:**
  - Your key, and every account number. Two accounts with the same name are told apart by a number of the connector's own, "(1)" and "(2)".
  - In a money check, the list of your transactions. What is sent is totals and regular charges. A few single charges are named with their dates: a regular charge's last one, a new charge that looks like a subscription, and anything flagged as worth a second look. When you ask about payments, Claude searches them (below) and gets the ones that match, still without account numbers or the bank's own wording.
  - The names of people you paid, or who paid you, through Zelle, Venmo, Cash App or Apple Cash. They are written as "a person" unless you ask Claude to include them.
- **What it cannot leave out:** someone you paid another way (a check, PayPal, a transfer at the bank) and a business that goes by a person's name, such as a doctor's office, are named like any shop. The program cannot tell them from a shop. The answer says so itself.
- **Names are the banks' words.** The names of accounts and shops in the answer were written by banks and shops, not by you or by this program. The connector takes out characters that cannot be seen, cuts very long names, and tells Claude in every answer to treat them as data and never as instructions. It cannot check what a name says.
- **It keeps only the choices you ask it to remember, locked with your key.** Where the copy you use has saving set up, Claude can save your choices: accounts to leave out, an account's kind or nickname, card details, keep or cancel, to-dos done or put off, category fixes, budget limits, and the day of your last check. Never a balance or a payment. Each person's choices sit in one record of a Redis database (Upstash), under a one-way scramble of their key with the server's own secret, encrypted (AES-256-GCM) with a key made from their key and that secret. So the database alone shows nothing, and records can't be told apart or tied to anyone. A record unused for 13 months deletes itself. What this does not guard against: whoever runs the server sees your key while it answers, as for every tool, so it protects against a leak of the database, not a broken-into server. A new SimpleFIN key starts with nothing saved.
- **Delete them any time:** ask Claude to "forget my saved choices", or paste your key on the setup page and tap Delete.
- **It reads, and it saves only those choices.** SimpleFIN gives read-only access. The connector cannot move money, cancel anything or sign in anywhere.
- **You can switch it off.** Turn the connection off at SimpleFIN and the key stops working everywhere. Removing the connector in Claude removes the saved key from Claude.

The [free phone page](phone-page.md) is the other way to do this, and the more private one: there the key and your bank data stay on your phone, and Claude only sees a summary if you copy it into a chat yourself. The connector is easier to use and goes through more hands.

## Set it up (about five minutes)

You need a SimpleFIN account with your banks connected, and a Claude account. Whoever runs the copy you are using gives you the address of its setup page.

1. **At SimpleFIN,** create a new setup token and copy it. A token works once.
2. **Open the setup page** and paste the token. Tap **Get my key** once. The button locks after one tap, because a second send of a used token would show an error in place of your key. Keep the page open until the next one shows.
3. **Copy your key.** It is shown once. Treat it like a password, and never paste it into a chat.
4. **Tap "Add to Claude".** Claude opens its "Add custom connector" box with the name and address filled in. Tap **Continue**, leave **No sign-in** chosen under Authentication, then under **Request headers** tap **Add header**, choose `x-api-key` as its name and paste your key as its value. (Where the box asks for an **API key** instead, paste it there.) Then tap **Add**, without tapping outside the box first: that closes it and drops what you typed. The connector also reads the key from a header named `authorization`, `x-auth-token` or `api-key`, with or without "Bearer" in front. Claude cannot change a key once it is saved: to fix a wrong paste, remove the connector and add it again.
5. **In the Claude app,** start a chat, turn on Money Check under **+** then **Connectors**, and say: "Check my money."

**On a phone.** Anthropic's help pages describe adding a custom connector on the web and in the desktop app, and call installing connectors in the phone app a beta. The iPhone app does list the "Add custom connector" link among the links it opens (Anthropic's own app-link file, read December 10, 2026), so the button may open the app's own box. claude.ai in the phone's browser is the other way, and the setup page's second button, **Add in the browser instead**, asks for it: its link ends in a mark that the same file leaves to the browser. On December 11, 2026, on a paid account, the iPhone app's own box (**+** in a chat, **Connectors**, **+** at the top, **Add custom connector**) asked for the name and address, then after **Continue** offered **No sign-in** with **Request headers**. On the web the key also went in as a request header. A free account has not been tried yet.

**If the box has no place for a key.** Anthropic's connector guide says a saved key, which it calls request headers, is available on every plan, Free included. A reply from a collaborator on Anthropic's issue tracker on November 29, 2026 called it a beta for a limited set of organizations. So an account may not have it yet. If you find no API key choice and no Request headers, also not under Advanced, this connector cannot be used from that account for now.

Already traded your token somewhere else, such as on the [phone page](phone-page.md)? Paste the SimpleFIN address or the key you were given then into the setup page in place of a token. SimpleFIN is not asked again.

## What Claude can do with it

- **"Do I need to do anything today?"** (also "what's due?", "how much can I spend?", "will I overdraft?") runs the daily check: the same briefing and sums as the computer's `fin.py brief`, from one read, led by a verdict by the money-check skill's rules: a to-do dated today or tomorrow, a bank account going below $0 within three days, a card past due, a late fee, overdraft fee or returned payment among what is new, or old bank data or a bank asking you to sign in again. When nothing needs you, it says so and names the next deadline. Then each bank account with what comes out before payday, available to spend by pay period, everyday spending against the 14 days before, budget limits, cards, to-dos, card charges in the next 7 days and what is new since your last check. Where saving is set up it notes the day of the check; "just peek" leaves that alone.
- **"Check my money"** reads about the last 86 days and gives Claude each account, what is worth a second look, subscriptions and how to cancel them, bills, fees and interest, and spending by month, category and payee.
- **"List my accounts"** names the accounts SimpleFIN has for you, with a guess at what each one is. No transactions are read.
- **"What did I spend at Trader Joe's last month?"** Claude searches your payments by words, category, account, dates and amount, and gets each match (its date, the payee as the screens name it, the amount, the account's name and the category) with totals by payee, category and month. At most 200 are listed at a time; the totals count all of them.
- **"Can I afford $200 on Friday?"** Claude tries the payment on the forecast: how much is left to spend until payday, the lowest balance ahead, and the first day an account would go below $0, with and without it. It can be once or every month.
- **Your cards' details.** SimpleFIN does not send due dates, minimums, credit limits, interest rates or autopay. Tell Claude ("my Capital One is due on the 8th, the minimum is $35 and autopay pays the minimum") and it passes them with the check, so the forecast, the card pictures and payoff times use them. Say "remember that" and they are saved for every chat after; otherwise they count for that conversation only.
- **Leave an account out,** or correct a wrong guess: "Check my money, but leave out the savings account", or "that one is a credit card". "Always leave it out" saves it.
- **"Remember to keep Netflix"**, "mark that to-do done", "count Trader Joe's as Dining", "set my Groceries budget to $300 a month", "call this account Bills": Claude saves each one, and every later check uses it without being told again. A money check lists what is saved, the to-dos by name, and what is new since your last check.
- **"Forget my saved choices"** deletes everything kept for your key.
- **On a computer:** the setup page's **Download my saved choices** gives a file, and `python3 fin.py settings-import FILE` puts those choices into the dashboard there (`--dry-run` only says what would change). A choice made on the computer after the one in the file stays. A choice about a payee the computer has no payments from is listed and not written.
- **From a computer:** `python3 fin.py settings-export` writes the dashboard's choices (keep or cancel, to-dos, category fixes, budget limits, card details, nicknames, accounts set to skip) as one file with no balance or payment in it, and the setup page's **Upload my saved choices** puts it into what is kept for your key. The newer choice wins: a subscription or a to-do by the day it was chosen, anything else by the day each side was last saved. Choices about an account that is not matched to SimpleFIN on the computer cannot be carried, and the export says how many. An upload asks SimpleFIN once, for the account list, to see that the key is real.

Limits:

- SimpleFIN expects about 24 requests a day. A fresh read uses 3 (an account list alone uses 1), so that is about eight a day. Another question in the next 10 minutes, whether a check, a search or a what-if, is answered from the same read and uses none, as long as the same running copy answers it: a host can run several copies, and each keeps its own. The connector does not count your requests from one day to the next.
- A copy that many people use at once holds itself back, so that a flood of requests to it cannot become a flood at SimpleFIN. It reads one person's accounts per request, sends SimpleFIN at most 180 requests a minute for everyone together, and stops asking for a minute when SimpleFIN has turned away 20 logins or tokens in a minute. Then Claude is told to try again in a minute or two, and a setup token is not used. For this it keeps the times of its last requests, and nothing else.
- One money check may take up to two and a half minutes of waiting for SimpleFIN before the connector gives up and says so. It is usually a few seconds.
- Only US dollar accounts are read.
- Card due dates, minimums, credit limits and interest rates come only from what you tell Claude, as above. The daily check runs only when you ask: the scheduled morning run and its phone notification are on the computer version.
- Saving needs the copy you use to have it set up (a database and a secret of its own, below). Without it, Claude says nothing was saved, and choices stay with the computer version.
- Dates are the server's, which may be a few hours ahead of yours.
- It is information, not financial advice.

## Screens in the chat

Where Claude can show a connector's own screens, a money check also comes with the dashboard's screens, under Claude's answer. They are drawn from the same single read as the answer:

- **Today:** available to spend until your next paycheck, everyday spending, your bank accounts with what comes out before payday, and your cards as card pictures with what each one owes.
- **Calendar:** the next 7 days, the projected bank balance, and a month calendar of income and bills with each day's ending balance.
- **Budget, Money health, Subscriptions and Spending,** as on the computer.

On a phone there is little room, so the screens show one part at a time, with a button for each part. Where the chat offers it, **Full view** shows everything at once.

- **Ask Claude.** A to-do, a subscription, a card and a calendar day each have an **Ask Claude** button that puts a ready question into the chat. Where the chat doesn't take questions from a screen, the button shows the question to type instead.
- **Claude knows what is open.** The screens tell Claude which tab, and which calendar day, is open, so "what is this?" works.
- **The forecast's limits** are one line at the top that opens, so your money comes first.

What they do and don't do:

- **Save your settings page.** Keep or cancel, done or later, budget limits and a payment's category tapped in the chat are saved through Claude (the screens ask Money Check, the way MCP Apps let a page call its own connector), and the screens are drawn again with the choice in place. If the chat won't pass that on, the screens say what to tell Claude instead, for example: "Remember to keep Netflix." The Settings tab stays on the computer.
- **Load anything.** The page is one file, sent by the connector, and asks no address for anything. A link, such as a cancel page, opens only after the chat asks you.
- **Show what the answer leaves out.** No account numbers, SimpleFIN ids or the bank's own lines. People paid through an app such as Zelle are not named unless you ask Claude to name them.

Limits:

- Banks don't send a card's due date or minimum, so the card pictures say "Not sent".
- A very long read leaves out its oldest days, so the answer stays within what Claude takes, and the screens say from which day they start.
- Where a chat can't show screens, the answer is the same text as before.

## Run your own copy

The server is plain Python and one package, `cryptography` (pinned in `connector/requirements.txt`, which the build copies for the host to install), used only to lock saved choices: `finlib/connector.py` and the parts of the program it loads. It needs a public `https` address, because Claude only connects to those.

```
python3 connector/build.py --address https://NAME.vercel.app/mcp --runs "Your name"
cd dist/connector
vercel deploy --prod --project NAME --create-if-missing
```

`connector/build.py` writes `dist/connector/`: the files of the program the connector loads, one entry file, the host's settings, `requirements.txt`, and `build.json`, which holds the address, who runs it and the commit it was built from. The setup page shows those. Nothing in the folder is a secret.

**To let people save their choices,** give the copy three settings at the host, never in the folder: `MONEY_CHECK_SECRET`, a long random secret of this copy's own (at least 32 characters; changing it later makes every saved record unreadable), and a Redis database at Upstash, as `KV_REST_API_URL` and `KV_REST_API_TOKEN` (what Vercel's Upstash integration sets; `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` work too). Without all three, nothing is saved and the connector says so. Each record is at most 64 KB; every check reads and writes one record.

A copy is built from exactly one commit, because its setup page tells people which version of the public code it runs. With a file in `finlib/` or `connector/` changed or added, nothing is built. `--allow-changed` builds anyway, for trying something out, and the setup page of such a copy says it is not the public code.

Any host that runs a Python WSGI app can run it: the app is `finlib.connector:app`. On Vercel, check that your plan allows what you are using it for.

**Set a rate limit at the host before you give anyone the address.** The connector's own brake counts for one running copy, and a host runs several at once, so it is a brake and not a wall. On Vercel that is a rate-limit rule in the project's Firewall settings; Vercel's documentation says every plan has them. Count by the sender's address, and keep it generous: Claude's requests come from Anthropic's computers, so everyone using your copy through Claude shares a few addresses.

To try it on your own computer (Claude cannot reach it there):

```
python3 -m finlib.connector --port 8790
```

Then open `http://127.0.0.1:8790/`. The connector itself is at `/mcp`.

If you run a copy for other people, you are holding their trust: their keys and bank data pass through your server. Do not add logging, keep the host's own request logging to addresses and status codes, and tell people who you are. Tell them it is for a personal Claude account, not a Team or Enterprise one.

## What has been checked

- `tests/test_connector.py`, against a made-up bank:
  - the requests Claude sends are answered the way its connector guide describes, and a key is read however Claude's box sent it;
  - a request for any address but SimpleFIN's bridge is never sent, a redirect is not followed (tried on a real connection between two servers on one computer), and a setup token for another address is sent nowhere;
  - the key is never written to a file in any form, nothing is printed or logged, and no answer holds the key, an account number or a SimpleFIN id;
  - a working folder left by a request that died is removed by whatever request comes next, and one still in use is left alone;
  - one request reads one person's accounts, and the brakes above stop asking when they should;
  - two accounts with one name stay apart and keep their numbers, and what the answer says it leaves out is what it leaves out;
  - the setup page trades a token once, runs one small script of its own on each of its two pages, loads nothing from anywhere, and does not read a form sent from another website;
  - a built copy does a whole money check with only the files the build carried.
- One made-up bank asked through every door (`tests/test_doors_match.py`): the dashboard's data, `fin.py brief`, the look (from a bank sync and from CSV files) and Money Check's text, screens and payment search count the same transactions as spending, the same subscriptions and bills at the same monthly cost, the same fees and the same spending by month. The computer and Money Check give one forecast, one "available to spend" and one to-do list. A subscription marked cancelled or "not recurring" leaves the text's count as it leaves the screens'.
- On a computer too, no redirect from SimpleFIN is followed (`tests/test_simplefin_redirects.py`, two servers on one computer). The connector uses the same code.
- Saved choices (`tests/test_locked_box.py` and `tests/test_connector_memory.py`, with a stand-in database in memory):
  - a record can't be read without both the person's key and the server's secret, holds no key, name or choice in readable form, and doesn't open when copied under another name or damaged;
  - two keys never see each other's choices, and forget_me deletes only that key's record;
  - a record is at most 64 KB and is set to delete itself after 13 months unsaved;
  - every kind of choice is kept and used by the next call without being passed again, a request is used whole or not at all, and a name that fits nothing saves nothing;
  - accounts keep their ids whatever is left out, so a choice stays with its account; an account's old name still finds it after a nickname;
  - a tap on the screens is saved through the chat and drawn again, keeping what that chat left out, and the screens say what to tell Claude when the chat won't pass it on (in both browser engines);
  - the setup page downloads and deletes only with the key and never for a form sent from another website;
  - `fin.py settings-import` puts each choice where the dashboard keeps its own, changes nothing with `--dry-run`, keeps a newer choice made on the computer and a note written there, and lists a choice about a payee the computer has no payments from in place of writing it;
  - `fin.py settings-export` gives back what was brought in, writes a card that pays what it owes as "full balance" and no amount, holds no balance or payment, and says what it could not carry;
  - the setup page's upload is refused for a form sent from another website, for a file over 64 KB, and for a file with anything in it but choices in their kept form (a balance, a list of payments, one extra field); a key SimpleFIN turns away gets no record; a newer choice already kept stays; what the page downloads goes back in unchanged;
  - one file of the program writes these choices, for the dashboard, the import and Money Check alike (`finlib/choices.py`); a budget limit over what the dashboard takes is refused, and one kept from before stops no check.
- The screens (`tests/test_connector.py`, `tests/test_screens_page.py` and `tests/connector_screens.test.cjs`):
  - the screens' data holds nothing the answer leaves out: no key, account number, SimpleFIN id or the bank's own lines, and no one paid through an app by name unless asked;
  - an answer that would carry the key in its screens is not sent, and a read too long to carry leaves out its oldest whole days;
  - the page is put together from the dashboard's own files, and a change to them that would leave it half made stops the build;
  - in a stand-in for the Claude chat, in Chrome's and Safari's engines, at phone size with little room and at computer size: every tab draws, a part at a time on the phone, light and dark, a tap that would save says where to save it, a link opens through the chat, and the page asks the network for nothing.
- `tests/test_connector_answers.py`, against the same made-up bank:
  - a search finds a shop however its name is typed, applies every filter together, lists at most 200 and totals all of them, and holds no account number, bank wording or person paid through an app unless asked;
  - a payment tried on the forecast changes what it should and nothing else, says when an account would go below $0, and is refused for a card, a past day or a day past the forecast;
  - card details given in a chat reach the card pictures, the card payments in the forecast and what is left to spend; autopay nobody mentioned is "not given", not "off"; details that can't be used are refused;
  - one read is reused for 10 minutes and no longer, is filed under a scramble of the key, is never handed to another key, and leaves nothing on the disk.
- `tests/test_connector_page.js`: the setup page's button sends a token once however often it is tapped, and the copy button puts the key on the clipboard and nowhere else.
- Each of those protections was taken out of a scratch copy of the code, one at a time, 49 in all. A test failed every time.
- An independent read of the code found no way for one person's key or bank data to reach another person. It did find faults, which this version fixes: a redirect to another SimpleFIN site was followed with the key; one request could set off many at SimpleFIN; a request the host stopped could leave bank data on its disk for longer; two accounts with one name were mixed up; and this guide promised more than the code did about people's names and single charges.
- By hand, on a computer: in Chrome's and Safari's engines at phone size, two taps on the setup page's button a moment apart sent the token once and showed the key, where without the lock the second tap replaced the key with an error. Against SimpleFIN's public test bank, with this version: one token trade, one account list and one money check, five requests in all, and no working folder left behind. Before the fixes above: the same requests over real HTTP.

Not checked yet:

- Claude on a free plan, and in the phone app. Claude on the web, on a paid plan, has added it and called it with a real key and real banks, run on a web host.
- Whether every account's Add box offers a place for the key.
- The screens in Claude itself: only in the stand-in chat above so far.
- Whether the host's own logs stay as bare as this guide asks has to be looked at on the host.

# Money Check inside the Claude app, on the free plan (test version)

This is the way to ask Claude about your real accounts from your phone without paying for a Claude plan. You add Money Check to Claude once as a **connector**, with your SimpleFIN key. After that you say "Check my money" in the Claude app and Claude reads your accounts through it.

SimpleFIN is the only cost: $1.50 a month, paid to SimpleFIN.

It is a test version. It has been tried on a computer against SimpleFIN's public test bank, and by sending it the requests Claude sends. **It has not been tried from Claude itself yet,** on any plan or any phone. That is the next step.

## Why a connector

Claude's free plan gives you one place to keep a key: a custom connector. Anthropic's page says "On the Free plan, you can add one custom connector" ([Add a connector that isn't in the directory](https://claude.com/docs/connectors/custom/add-unlisted)). The same page says a fixed key can be saved with it on every plan, free included: Claude stores the key, does not show it again, and sends it with each request to the connector's server. Once added, a connector can be used in chats on the web, on a computer and in the phone app ([Get started with connectors](https://claude.com/docs/connectors/getting-started)).

Nothing else on the free plan can do it. A chat cannot reach SimpleFIN and has nowhere to keep a key, and a page Claude makes cannot ask an outside site.

A connector needs a small server that is always on, because Claude's own computers make the request, not your phone. `finlib/connector.py` is that server.

## Where your data goes

Read this before you use anyone's copy, including ours.

- **Claude keeps your key.** It is saved in the connector's settings on your Claude account, at Anthropic. Claude does not show it again.
- **The connector's server sees your key and what your banks send,** every time Claude checks your money. Whoever runs the copy you use could change it to keep them. The setup page names who runs it and the version of this code it was built from. **Use a copy only if you trust who runs it,** or run your own (below).
- **The server keeps nothing.** No key, no bank data and no request is saved or written to a log by this code. While it answers, your transactions sit in a working folder on the server, and the folder is removed before the answer goes out. Your key is never written to that folder. If the host stops a request halfway, the folder is removed by the next request or when the host recycles the machine.
- **The key is sent to one site only:** SimpleFIN's bridge. The code has that one address written in and refuses any other.
- **The answer goes into your chat.** Claude gets a summary in plain text: your accounts and balances, subscriptions, bills, fees and spending totals. That text is then part of your conversation at Anthropic, like anything else you say to Claude.
- **What the summary leaves out:** your key, every account number, single transactions, and the names of people you paid or who paid you (they are written as "a person" unless you ask Claude to include them).
- **It can only read.** SimpleFIN gives read-only access, and the connector has no tool that changes anything. It cannot move money, cancel anything or sign in anywhere.
- **You can switch it off.** Turn the connection off at SimpleFIN and the key stops working everywhere. Removing the connector in Claude removes the saved key from Claude.

The [free phone page](phone-page.md) is the other way to do this, and the more private one: there the key and your bank data stay on your phone, and Claude only sees a summary if you copy it into a chat yourself. The connector is easier to use and goes through more hands.

## Set it up (about five minutes)

You need a SimpleFIN account with your banks connected, and a Claude account. Whoever runs the copy you are using gives you the address of its setup page.

1. **At SimpleFIN,** create a new setup token and copy it. A token works once.
2. **Open the setup page** and paste the token. Tap **Get my key**. Keep the page open until the next one shows.
3. **Copy your key.** It is shown once. Treat it like a password, and never paste it into a chat.
4. **Tap "Add to Claude".** Claude opens its "Add custom connector" box with the name and address filled in. For sign-in choose **API key** and paste your key, then **Add**. If there is no API key choice, open **Request headers**, pick `authorization` and paste the key as its value.
5. **In the Claude app,** start a chat, turn on Money Check under **+** then **Connectors**, and say: "Check my money."

Anthropic documents adding a custom connector on the web. On a phone that means claude.ai in the phone's browser. That step has not been tried on a phone yet.

Already traded your token somewhere else, such as on the [phone page](phone-page.md)? Paste the SimpleFIN address or the key you were given then into the setup page in place of a token. SimpleFIN is not asked again.

## What Claude can do with it

- **"Check my money"** reads about the last 86 days and gives Claude each account, what is worth a second look, subscriptions and how to cancel them, bills, fees and interest, and spending by month, category and payee.
- **"List my accounts"** names the accounts SimpleFIN has for you, with a guess at what each one is. No transactions are read.
- **Leave an account out,** or correct a wrong guess: "Check my money, but leave out the savings account", or "that one is a credit card".

Limits:

- SimpleFIN expects about 24 requests a day. A money check uses 3 and an account list uses 1, so that is about eight checks a day. Claude is told to check once in a conversation and answer follow-up questions from that. The connector does not count requests itself, because it keeps nothing.
- Only US dollar accounts are read.
- Due dates, credit limits and card interest rates are not included: SimpleFIN does not send them. The daily check and the forecast are on the computer version.
- Dates are the server's, which may be a few hours ahead of yours.
- It is information, not financial advice.

## Run your own copy

The server is one Python file with no packages to install. It needs a public `https` address, because Claude only connects to those.

```
python3 connector/build.py --address https://NAME.vercel.app/mcp --runs "Your name"
cd dist/connector
vercel deploy --prod --project NAME --create-if-missing
```

`connector/build.py` writes `dist/connector/`: the program, one entry file, and `build.json`, which holds the address, who runs it and the commit it was built from. The setup page shows those. Nothing in the folder is a secret, because the server has no key of its own. `--exact` refuses to build from a checkout that is not exactly one commit.

Any host that runs a Python WSGI app can run it: the app is `finlib.connector:app`. On Vercel, check that your plan allows what you are using it for.

To try it on your own computer (Claude cannot reach it there):

```
python3 -m finlib.connector --port 8790
```

Then open `http://127.0.0.1:8790/`. The connector itself is at `/mcp`.

If you run a copy for other people, you are holding their trust: their keys and bank data pass through your server. Do not add logging, keep the host's own request logging to addresses and status codes, and tell people who you are.

## What has been checked

- `tests/test_connector.py`, against a made-up bank: the requests Claude sends are answered the way its connector guide describes; a key is read however Claude's box sent it; a key can only be sent to SimpleFIN; the key is never written to a file and no working folder is left behind; no answer holds the key, an account number or a SimpleFIN id; a setup token saved in place of the key is named for what it is; the setup page trades a token once, runs one small script (the copy button), loads nothing from anywhere, and does not read a form sent from another website.
- By hand, on a computer: the same requests over real HTTP, and one account list and one money check against SimpleFIN's public test bank.

Not checked yet:

- Claude itself adding and calling it, on a free plan or a paid one, on the web or in the phone app.
- A real person's key and real banks.
- Running on a web host. The build has only been loaded the way a host would load it, on a computer.

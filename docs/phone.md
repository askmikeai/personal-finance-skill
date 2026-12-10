# Use it in the Claude app, on a phone

The dashboard in this repository needs a computer. This page is the part that does not: you give Claude your bank and card files in a chat, and it tells you every subscription and regular charge in them, what each one costs, and what looks wrong.

It works in the Claude app on iPhone and Android, and the same way on claude.ai and in the desktop app.

## What you get

- **Subscriptions**: each one, what it costs a month and a year, which card pays, and how to cancel it where the steps are known. A charge from a company the program has never heard of still counts when it takes the same amount on a schedule. Those are marked, so you can say which are not subscriptions.
- **Worth a second look**: a charge that came twice, a price that went up, one service billed to two cards, several of the same kind at once, late and overdraft fees.
- **Bills and other regular payments**, such as rent you send to a person, listed apart from subscriptions.
- **Spending**: by month, by category, and your biggest payees.
- **One page** with all of it, made to be read on a phone.

It cannot say how much you have available to spend or what is due this week. Those need your balances and due dates, which are not in these files. The dashboard on a computer has them.

## 1. Get your transactions as files

You need one file for each account you pay from: checking, and every credit card. A card you leave out is spending that does not get counted.

- **Most banks and cards.** Sign in on the bank's website. The phone app often has no export. Open the account's list of transactions, find **Download** or **Export**, and choose **CSV** (some banks call it "Comma Separated" or "Excel"). Pick the longest range it offers, 12 months if you can.
- **Apple Card.** In the Wallet app, tap Apple Card, then Card Balance. Under Statements, tap **Export Transactions**, choose a start date and an end date, and pick CSV as the file format.
- **Only PDF statements?** Attach those instead. Claude can read them, but less reliably than a CSV, and it will tell you which figures came from a PDF.

Three months is the least that shows a monthly charge as recurring. A full year also shows the yearly ones.

## 2. Send them to Claude

1. Open the Claude app and start a new chat.
2. Tap **+** and attach your files.
3. Send this message:

   ```
   Check my money. Clone https://github.com/askmikeai/personal-finance-skill and follow its skills/money-look/SKILL.md on the files I attached.
   ```

That is all. Claude downloads this program, runs it on your files and answers in the chat.

To see what it does before you use your own files, send this instead, with nothing attached:

```
Clone https://github.com/askmikeai/personal-finance-skill, follow its skills/money-look/SKILL.md and show me the demo.
```

The demo is a made-up year of transactions.

## 3. Read the answer

Claude replies with the subscriptions it found, what is worth a second look, and a file named `money-look.html`. Tap the file to open the page.

If Claude was not sure about a file, for example whether it is a bank account or a credit card, it says so under "Check these". Answer in plain words ("that one is my Discover card") and it runs again.

You can keep asking in the same chat:

- "How do I cancel the second one?"
- "The $900 Zelle is my rent."
- "Papertrail is a shop, not a subscription."
- "Here is my other card too."

## Add it as a skill, so you only say "check my money"

A skill is a set of instructions Claude keeps in your account. With this one added, you attach your files and say "check my money". There is nothing to paste.

1. Download [`money-look.zip`](https://github.com/askmikeai/personal-finance-skill/releases/latest/download/money-look.zip). It holds the skill and a copy of the program, so it also works where Claude has no internet access.
2. On claude.ai or in the desktop app, open **Customize**, then **Skills**. Click **+**, then **Create skill**, then **Upload a skill**, and choose the ZIP file.
3. Back on your phone, start a chat, attach your files and say "check my money".

The skill belongs to your account. Anthropic's documentation says skills are used in chats on the web, in the desktop app and in the mobile apps. Its help pages describe adding one on the web and in the desktop app only, so do step 2 on a computer, or on claude.ai in your phone's browser.

To build the ZIP yourself from a copy of this repository: `python3 skills/build_zip.py`.

## If it does not work

- **Claude says it cannot run code.** Turn on **Code execution and file creation**: in the app, open the side menu, tap the gear (or your initials), then **Capabilities**. Anthropic's help page says it is available on every plan, the free one included.
- **Claude says it cannot download the program.** Personal plans let Claude's code reach GitHub. A work account may have that turned off by its administrator. Use the ZIP from the section above, which needs no download.
- **A file was left out.** Claude tells you which one and why. Usually it is a PDF or a spreadsheet where a CSV was needed, or an export that holds investments rather than spending.
- **The numbers look wrong.** Look at "Check these" in the answer, and at "What was read" at the bottom of the page: it lists each file, what it was taken to be, and how much of it was counted as spending.

## Privacy: what is different here

The rest of this project keeps everything on your own computer. This way does not, and you should know it before you use it:

- **The files you attach are sent to Claude**, which is run by Anthropic, the same as anything else you put in a chat. They are read there, and the program runs in Claude's own workspace, not on your phone.
- **Nothing is sent anywhere else.** The program makes no internet connection. It works in a scratch folder and deletes it when it is done. The page it writes loads nothing from the internet.
- **Nothing connects to your bank.** There is no bank sign-in and no bank sync here. Claude only sees the files you chose to attach.
- **Each chat starts fresh.** Nothing is remembered between chats, so attach all your files each time.
- Bank exports usually show only the last four digits of an account or card number. Look at a file before you attach it if you are not sure what is in it.

If you would rather keep your files on your own computer, use the dashboard described in the [README](../README.md), or run the same look there: `python3 fin.py look ~/Downloads/checking.csv ~/Downloads/card.csv`.

## What it never does

- It cancels nothing, pays nothing and changes nothing. It tells you the steps and you do them.
- It never asks for a bank password, a card number or a full account number. If a chat ever asks you for one, do not give it.
- It is bookkeeping, not financial advice. It adds up what is in your files. What to keep and what to cancel is your call.

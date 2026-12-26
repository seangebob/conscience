# Trying conscience for someone

Thank you for trying this. conscience reads the Messages history on your Mac and builds a private page showing who you talk to and how each relationship changed over time. It has only ever run on one person's messages, so what it gets wrong on yours is the most useful thing you can tell us.

**Your messages stay on your Mac.** conscience works on a copy, never changes Messages or Contacts, and sends nothing anywhere. At the end you get a short report made of counts. You read it first, and you decide whether to send it.

## What you need

- A Mac with Apple Silicon (M1 or later) on macOS 14 or later. Apple menu › About This Mac shows both.
- Your messages in the Messages app on that Mac.
- About 1 GB of free disk space, or more for a very long history.
- For the optional summaries: 16 GB of memory and a 7.6 GB download.

You'll type commands in the Terminal app. Paste them one block at a time.

## 1. Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), the tool that sets up everything else. Then open a new Terminal window and run:

```sh
git clone https://github.com/seangebob/conscience.git
cd conscience
uv sync
uv run python scripts/fetch_model.py
uv run python scripts/fetch_places.py
```

If macOS offers to install the command line developer tools, accept, wait for it to finish, and run the block again. These are the only downloads, unless you add the summaries.

## 2. Build your page

```sh
export UV_OFFLINE=1
uv run python -m conscience start
```

**The first time, it stops and opens System Settings.** macOS makes you switch on access to Messages yourself: turn on Full Disk Access for the app it names, choose **Quit & Reopen**, and open Terminal again. Then:

```sh
cd conscience
export UV_OFFLINE=1
uv run python -m conscience start
```

It copies your messages, builds everything and opens the page in your browser. If it stops, it says why and what to do; [troubleshooting.md](troubleshooting.md) has more on each message. If you get stuck, note where. That is worth reporting too.

You need `cd conscience` and `export UV_OFFLINE=1` again in every new Terminal window.

**Summaries (optional).** The page works without them. To add written summaries of each relationship, follow [step 9 of the setup guide](setup.md) to start the local model, then run `start` again. The model runs on your Mac too.

## 3. Look at your page

Spend ten minutes with it, then answer these. **Use counts and descriptions, not names or messages**: "2 of my top 20 were shown as a number", not who they were.

1. Did `start` get you to the page without help? Where did you get stuck?

   >

2. Of the 20 people you talk to most, are any missing, merged with someone else, or shown as a number? How many of each? (`uv run python -m conscience people` lists people, most messages first.)

   >

3. For the people you know best, is the shape right: steady, faded, new, reawakened or seasonal? How many are wrong, and in what way?

   >

4. Are the places real places? Are any missing that you'd expect? How many?

   >

5. If you have summaries, read five. Click each sentence's citations. Is any sentence not shown by the messages it cites? How many?

   >

## 4. Make the report

```sh
uv run python -m conscience report
```

It usually takes a few seconds, because it only runs steps that are missing or didn't finish. Every part of it is a count, a result or the name of a check:

| Part | What it says |
|---|---|
| First line | Your Mac's chip and memory, and the versions of macOS, Python and conscience |
| Steps | Whether each step worked. `current` means it was already done; `not built` beside `narrate` and `ground` means you have no summaries |
| Counts | How many messages, people, places and so on |
| doctor | Checks of your Mac's setup. Only the names of the ones that didn't pass |
| verify | Checks of what was built. "To review" is something to look at, not an error |

**Read it before you send it.** You should find no names, phone numbers, emails, places or messages. If you do, don't send it: say only that you found one, and in which part. If a line says it "was left out", conscience found a word there that is also a name in your data, and hid it.

`FAIL` lines are fine to send. They are what the report is for.

## 5. Send it

Send the report and your answers to the person who asked you to test, in a private message. Leave out any line you'd rather not share.

**Never send anything else,** even if someone asks:

- a screenshot of the page or of your messages
- the page itself, or anything in its folder
- any file from `~/Library/Application Support/conscience`, such as `memory.db`, the `snapshots` folder or a `report-….log`
- the output of commands that show names, such as `conscience people`

All of these can hold your messages, or the names and numbers of people who haven't agreed to share them.

## 6. Remove everything

Nothing was installed into Messages or Contacts, so removing conscience means deleting its folders. **This deletes the copy of your messages, your page and any corrections you made. It can't be undone.** Your messages in the Messages app aren't affected.

```sh
rm -rf ~/Library/Application\ Support/conscience
rm -rf ~/Library/Caches/conscience
```

Then:

- Delete the `conscience` folder you downloaded in step 1.
- Switch Full Disk Access back off for Terminal (System Settings › Privacy & Security › Full Disk Access), unless you use it for something else.
- If you added the summaries, run `ollama rm qwen3.5:9b` while the model's server is running, then close that window.
- If you ran the demo, also run `rm -rf ~/Library/Application\ Support/conscience-demo`.

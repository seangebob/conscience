# When something goes wrong

`conscience start` and the steps print the messages below. `doctor` checks for many of the same problems, and words some of them as a check: "Messages database readable", for example. Each message says what happened and the one thing to do. The wording lives in [conscience/failures.py](../conscience/failures.py), and a test checks that this page lists exactly the failures the code knows.

None of these messages names a person or quotes a message.

To ask someone for help, send them the output of `uv run python -m conscience report`: counts and check results only ([testers.md](testers.md)). If a step failed, its full log is in your data folder as `report-STEP.log`. Keep that one to yourself: it can hold names and numbers.

## Access

### No Full Disk Access (`no-access`)
macOS has no way for an app to ask for Full Disk Access, so `start` opens System Settings at Privacy & Security › Full Disk Access and stops. Switch on the app it names, choose **Quit & Reopen** when macOS asks, and run `start` again. Access goes to the app conscience runs inside: Terminal, iTerm, or VS Code if you use its terminal.

### Switched on, but the app wasn't restarted (`not-restarted`)
macOS applies Full Disk Access only to an app started after it was switched on. If `start` still has no access and the app has been running since before, it says so: quit the app fully with ⌘Q (closing its window isn't enough) and open it again.

### Switched on for a different app (`wrong-app`)
If the app was restarted and there's still no access, the switch is probably on for another app. A terminal inside VS Code is VS Code, not Terminal. `start` names the app to switch on; add it with **+** if it isn't listed.

### No Contacts on this Mac (`no-contacts`)
Messages can be read, but this Mac has no Contacts database, so people show as phone numbers and emails. `start` says so and carries on, and `doctor` and `report` count it as a warning, not a failure. If you keep contacts, open the Contacts app once, which is when it makes its database, and run `start` again. (A Contacts database that exists but can't be read is a missing Full Disk Access, above.)

### No Messages history on this Mac (`no-messages`)
There's no message database to read, so Full Disk Access isn't what's missing. Open Messages, sign in, let your conversations arrive, and run `start` again.

## The copy and the build

### Your messages changed since the copy (`copy-stale`)
Messages writes to its database all the time, so this is normal. To include what's new: `uv run python -m conscience start --refresh`.

### The build is out of date (`build-stale`)
Your copy of Messages, your Contacts or your corrections changed since the last build. `start` rebuilds from the step that changed and says so. There's nothing to do.

### Very little history (`little-history`)
Fewer than 300 messages leaves little for shapes and summaries. Nothing is wrong; the page shows what there is. If you expected more, Messages may keep the rest in iCloud (Messages › Settings › iMessage).

### The data folder is in a synced folder (`synced-folder`)
conscience refuses to write into iCloud Drive, Dropbox, Google Drive or OneDrive: a copy there would upload your message history. Use the default, `~/Library/Application Support/conscience`, or set `CONSCIENCE_DATA_DIR` to a local folder. An earlier version of `conscience report` could save a failed step's log there: if the synced folder holds any `report-….log`, delete it, as it may show names or message text.

## The local model

### No model server running (`model-not-running`)
Summaries are skipped and everything else is built. To have them, start `OLLAMA_NO_CLOUD=1 ollama serve` in another window and leave it running ([setup step 9](setup.md)).

### The model isn't downloaded (`model-not-pulled`)
The server is running but the pinned model isn't there. With the server running: `ollama pull qwen3.5:9b`, once (7.6 GB).

### The server isn't private (`not-private`)
Before anything is sent, the program on the model's port must be your own `ollama serve`, started with `OLLAMA_NO_CLOUD=1`. If it's the Ollama app's server, a server started without that setting, another user's, or something other than Ollama, nothing is sent: `narrate` and `ground` stop, `start` skips the summaries, and `doctor` fails. The message names what is on the port and how to stop it. To quit the Ollama app when it won't quit from the menu bar: `pkill -x Ollama`.

### A summary step failed partway (`summary-failed`)
If the model or its server stops during `narrate` or `ground`, `start` says which step failed, keeps the summaries already written, and still writes and opens the page, which doesn't need them. Run `start` again with the local model running to finish them.

### Not much memory (`little-memory`)
Summaries need about 16 GB of memory. With less, they may fail or be very slow; everything else works. `start --no-narrate` leaves them out.

## The Mac and the setup

### An Intel Mac (`intel`)
conscience needs Apple Silicon: ONNX Runtime, which the embedding model runs on, has no build for Intel macOS. On an Apple Silicon Mac, this message means the Python running it is an Intel build under Rosetta: reinstall uv for arm64, then `uv sync`.

### macOS too old (`old-macos`)
conscience needs macOS 14 or later. Update in System Settings › General › Software Update.

### UV_OFFLINE isn't set (`not-offline`)
Without it, uv may connect to check its downloads before conscience starts. That's uv, not conscience, but it's still a connection. Run `export UV_OFFLINE=1` in the terminal, or add it to your shell profile.

### The network guard blocked a connection (`network-blocked`)
Everything conscience runs is behind a guard that blocks any connection off this Mac. If something tries, the guard stops it, nothing is sent, and you see this message instead of the step's output. It's a bug in conscience: please report it, with the line that says what tried to connect. Never switch the guard off to get past it.

## Not detected yet

**A partial history.** With Messages in iCloud and Optimize Storage on, a Mac may hold only part of your history. There's no reliable sign of that yet. If the earliest dates look too recent, check Messages › Settings › iMessage.

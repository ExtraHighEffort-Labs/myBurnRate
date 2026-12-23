# myBurnRate 0.6.43

This release counts Codex in VS Code and Fast mode at its real price, reads Codex's 5-hour limit, stops storing session names, corrects many prices and asks before it uses another tool's sign-in. Your settings, connected tools and history stay.

**New address.** myBurnRate now lives at [ExtraHighEffort-Labs/myBurnRate](https://github.com/ExtraHighEffort-Labs/myBurnRate). Old links still work. Version 0.6.40 and older cannot update themselves across the move, so download the installer once.

## Get the update

| Installation | Next step |
| --- | --- |
| Installed Windows app on 0.6.41 or 0.6.42 | Open **Settings → General → Check for updates → Install & restart**. |
| New Windows 10 or 11 installation | [Download the x64 installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.43/myBurnRate_0.6.43_x64-setup.exe). |
| Installed Windows app on 0.6.40 or older | Download the installer once and run it over your copy. Your history stays. |
| Python 3.12 on Windows or Linux | [Download the wheel](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.43/burnrate-0.6.43-py3-none-any.whl) and install it in your existing environment. |

Portable copies are updated by hand.

## Read this first

- **Your Codex and Claude Code totals can go up.** Work in the Codex VS Code extension was skipped, Fast mode was valued at the Standard price, and the request that shortens a long Codex thread was not counted. The first start reads your files once more to correct this.
- **Session names are gone from your database.** Codex, Claude Code, ZCode and Antigravity can name a session after your first prompt, and earlier versions saved that name on your computer. The first check after this update clears it. The five newest automatic backups can still hold it until newer ones replace them.
- **Some past totals change.** Corrected prices apply to your history. Codex Auto-review drops a lot, because it was valued about 12 times too high from July 30. Older GPT, Gemini, Grok, GLM and DeepSeek usage that showed a dash now has a value.
- **Your limits stay as they are.** New installations now ask before the app uses another tool's sign-in or command. If you update, you are not asked. What was on stays on, and you can change it in **Settings → Sources**.
- **If you run your own hub,** update it before the computers that send to it. An older hub shows no value for Fast usage until you do. If you run a check before each restart, set `BURNRATE_HUB_PREFLIGHT` first.
- **macOS is no longer supported.** Version 0.6.42 was the last one for a Mac. Your history there stays in `~/.local/share/BURNRATE`.

## What is new

- Setup shows only the tools it found and stays until you choose Done. If it finds none, you can open sample data.
- On a new installation, setup asks once before it reads limits with the sign-in of Z.AI, OpenCode or Muse Code, or with the `agy` or Traycer command. Until you say yes, no sign-in is read for them, no command runs and nothing is sent.
- Codex's 5-hour limit is read on plans that have one, so a full Codex is no longer suggested as your backup.
- Claude Ultra accounts without a 5-hour limit get a full forecast.
- Two new switches turn off the `agy` and Traycer commands. A source you turn off now also stays off after a restart or an update.
- Uninstalling with **Also delete my myBurnRate data** removes your saved keys too. Version 0.6.42 and older leave them in Windows Credential Manager.
- If Microsoft Edge WebView2 is missing, the app says so and offers a link.
- The background service uses far less of your processor and disk when many Claude Code sessions or sub-agents are active. It no longer reads long sessions from the start on every check.
- It also uses about half the memory on a busy day, because it no longer keeps each of the day's replies in memory to show today's total.
- Notifications are short and carry the name and logo of myBurnRate. Opening Qoder without sending anything no longer brings up "Qoder isn't being recorded".
- The app is now called myBurnRate everywhere you see it. Folders and commands keep their names.

The [changelog](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.43/CHANGELOG.md) has everything.

## Known limits

- The installer is not code-signed, so Windows may warn you. If Smart App Control is on, Windows blocks it. [More about Windows warnings](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.43/docs/install.md#windows-warnings)
- Some usage is not counted, such as the request with which Claude Code shortens a long thread, and Codex runs started by an app that myBurnRate does not know. [What is not counted](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.43/docs/providers.md#usage-that-is-not-counted)
- Linux gets a basic window without limits or forecasts. A new installation there does not ask any provider for your limits.
- Tools inside WSL are not read by the Windows app.

## Verify the files

The installer and wheel include update signatures. Use the [verification guide](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.43/docs/install.md#verify-a-download) and [SHA256SUMS](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.43/SHA256SUMS) before a manual installation.

# Questions

- [About the numbers](#about-the-numbers)
- [Privacy and safety](#privacy-and-safety)
- [Tools and computers](#tools-and-computers)
- [Compared with other apps](#compared-with-other-apps)

## About the numbers

### Is the dollar amount my bill?

No. It is what the same tokens would cost at public API rates. If you pay $20 a month for a plan, you still pay $20. Use the amount to compare projects, models and plans.

### Why doesn't it match my provider's page?

Common reasons:

- Your provider counts use on other computers and on the web. myBurnRate sees only the computers you connect.
- The provider's page may use another time zone or day.
- Batch discounts, most regional prices and some Fast requests are [not included](pricing.md#what-the-value-leaves-out).
- Some requests are [not counted](providers.md#usage-that-is-not-counted), because the tool does not save their usage or the app does not read it.

If a model or a price looks wrong, [report it](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues/new?template=bug_report.yml) with the tool, the model and the date. Please leave out logs and prompts.

### How does it know when I'll run out?

It takes the percentage your tool reports, measures how fast it fell over the last hour, and carries on at that speed. If nothing moved in the last hour, it looks at the last day. The time changes when your pace does. [How forecasts work](native-app.md#pace-forecasts--desktop-notifications)

### Why is there no forecast for one of my tools?

It needs a few readings first. Some tools report no limit at all, so myBurnRate can only count their usage. A tool without a forecast is never suggested as a backup.

### Why does a price show as a dash?

The model has no known public price. myBurnRate shows `—` so you don't mistake it for free. An amount that leaves out an unpriced model ends with `+`.

## Privacy and safety

### Does it read my prompts?

The usage records are in the same files as your conversations, so myBurnRate has to open those files. It keeps the time, model, token counts and the project's name. It does not keep prompts, replies or code. [The full list](privacy.md)

### Does it use my logins?

- **Claude Code and Codex:** no. It reads limits those tools already saved. It opens Codex's sign-in file only for the account ID, to tell accounts apart. It never opens Claude's.
- **Z.AI, OpenCode Go and Muse Code:** only if you allow it, to ask the provider for your limits. It uses the sign-in that tool saved on your computer.
- **Antigravity and Traycer:** if you allow it, it runs their own command, which uses its own sign-in.

The last two stay off until you say yes, in setup or in **Settings → Sources**. If you updated from 0.6.42 or earlier, they stay as they were. On Linux, use the [variables](privacy.md#plan-checks).

### Why does Windows warn me about the installer?

It isn't code-signed yet, and Windows warns about unsigned apps that few people have downloaded. You can [check the download](install.md#verify-a-download) before you run it. If Smart App Control is on, Windows will block it. [What to do](install.md#windows-warnings)

### Does it slow down my computer?

It checks for new usage every 15 seconds and reads only what changed. The first look at a long history takes longer. If you notice it, [tell us](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues/new?template=bug_report.yml) how much memory and processor time it uses.

## Tools and computers

### Can I use it on Linux or a Mac?

On Linux you get a basic window with tokens and API value. Forecasts, backup suggestions, Plans and the mini monitor need Windows for now. [Install it](install.md#linux)

macOS is not supported. Version 0.6.42 was the last one that supported it.

### Does it count Codex in VS Code?

Yes, from version 0.6.43. It counts OpenAI's own clients: the Codex app, the CLI, the VS Code extension and the SDKs. A different app that runs Codex under its own name is left out until it is added. [Tell us](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues/new?template=new_tool.yml) which one you use.

### Does it read tools inside WSL?

The Windows app doesn't. It reads only files on Windows drives.

### Can I see several computers together?

Yes, with a sync server (a hub) that you run yourself. There is no myBurnRate cloud service to sign up for. [Self-hosting](self-hosting.md)

### Is it on PyPI, winget or the Microsoft Store?

No. The `burnrate` package on PyPI belongs to someone else. Download myBurnRate only from [GitHub Releases](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases).

### Can I try it without any AI tools?

Yes. Choose **See it with sample data** on the first screen. It uses invented numbers and changes nothing.

## Compared with other apps

There are good alternatives. These were checked in December 2026.

| If you… | Look at |
| --- | --- |
| use only Claude Code | Its own `/usage` screen |
| want to switch providers automatically | [CC Switch](https://github.com/farion1231/cc-switch) |
| want a quick report in a terminal | [ccusage](https://github.com/ccusage/ccusage) or [tokscale](https://github.com/junhoyeo/tokscale) |
| use a Mac | [CodexBar](https://github.com/steipete/CodexBar) |
| want cost by branch or pull request, or an app from the Microsoft Store | [CodeBurn](https://github.com/getagentseal/codeburn) |
| need a tool myBurnRate doesn't read | [token-monitor](https://github.com/Javis603/token-monitor) supports many more |

Several of these also show when a limit runs out. myBurnRate is for you if you use two or more plans on Windows and want to decide yourself which one to use next. It checks that the backup lasts for the whole gap, and it shows which gaps would lose their backup if you paused a plan. It only suggests. It never changes a setting in your tools.

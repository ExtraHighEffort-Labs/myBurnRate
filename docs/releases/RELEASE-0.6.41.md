# myBurnRate 0.6.41

This compatibility release prepares the Windows updater and live pricing for ExtraHighEffort Labs. You can keep using your current installation, settings and usage history.

- **On 0.6.40**, use **Check for updates** as usual. Both the Windows installer and the managed Python desktop can receive this release from the current repository.
- **On 0.6.39 or earlier**, if your updater reports an unexpected redirect, use the [signed update downloads for 0.6.41](https://github.com/ExtraHighEffort/myBurnRate/releases/tag/v0.6.41) once. Choose the Windows installer for an installed app or the wheel for an existing Python environment. Verify the download before installing.
- **Portable copies** still require a manual update.

After this update, the app checks the organization first. When the organization feed is absent, the app uses the existing repository. An invalid update or an unexpected redirect stops the update. The app keeps its pinned verification key and rejects downgrades.

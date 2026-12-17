# BURNRATE 0.6.37

- **Cloud usage** now shares one download per minute across Overview, standard Spend ranges and the tray for the selected computer scope. Cloud updates totals in the background and recalculates affected history when records arrive late or change.
- **Time ranges** can appear immediately when you switch between prepared views. The desktop checks for a fresh reading and clears saved views when the account changes.
- **History sync** avoids repeated database scans during large imports. The desktop shows 1,000+ pending events while a large backlog clears.
- **Migrated computers** no longer renew their device keys on every Cloud sync. This fixes interruptions while loading usage.
- **OpenCode Go** includes pricing for DeepSeek V4.1 Flash Fast, including weekday peak hours.

Update both the desktop and Cloud server to use shared reports. The first report after a restart can take longer while Cloud prepares your history. Uploads, individual tool filters and detail views use separate requests.

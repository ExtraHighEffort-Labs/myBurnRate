# myBurnRate 0.6.48

Plans now shows which usage goes with each subscription, how much accrued during the selected period and which entries may overlap. You can review several entries at once and undo a mistaken exclusion.

## What changed

- On **Plans**, compare fees with recorded usage across your computers. A recognizable Custom name such as *Muse Code* or *Antigravity Ultra* can now match its provider. Your saved provider takes priority. Ambiguous names stay unassigned.
- **Settings → Plans** has editable presets and a **Review overlaps** filter. Give personal and work plans distinct labels. Check dates and imported entries, select the rows you want to change, then preview the cost before confirming.
- **End tracking** keeps costs through the last active day. **Exclude mistakes** removes the selected entries from all totals and keeps their history for **Restore to totals**. None of these actions changes billing with a vendor.
- **Change name or price** starts a new term on the day you choose. Use **History & corrections** to fix an existing term. The report includes earlier prices and fees from ended plans when they fall within the period.

The update keeps your saved plans, usage, settings and paired computers. It does not rename, merge or exclude plans automatically. [Learn how to manage plans](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.48/docs/pricing.md)

## Get the update

If you run your own hub, [update the hub](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.48/docs/self-hosting.md#update-the-hub) before updating the computers that send to it.

| Installation | Next step |
| --- | --- |
| Installed Windows app on 0.6.41 or newer | Open **Settings → General → Check for updates → Install & restart**. |
| New Windows 10 or 11 installation | [Download the x64 installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.48/myBurnRate_0.6.48_x64-setup.exe). |
| Installed Windows app on 0.6.40 or older | Run the installer over your existing copy. Your history stays. |
| Python 3.12 on Windows or Linux | [Download the wheel](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.48/burnrate-0.6.48-py3-none-any.whl) and install it in your existing environment. |

Portable copies are updated by hand.

## Known limits

- If the records do not identify which account generated the usage, Plans compares the combined fees against that usage once. Missing prices and incomplete data can limit the comparison.
- Older versions can show excluded entries as ended before their first day. Update before editing these entries to see their saved dates and restore controls.
- The installer is not code-signed, so Windows may warn you. Smart App Control can block installation. [More about Windows warnings](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.48/docs/install.md#windows-warnings)
- The Windows app cannot read tools running inside WSL. The Linux window has fewer features. [Usage limitations](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.48/docs/providers.md#usage-that-is-not-counted)

## Verify the files

The installer and wheel include update signatures. For a manual installation, use the [verification guide](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.48/docs/install.md#verify-a-download) and [SHA256SUMS](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.48/SHA256SUMS).

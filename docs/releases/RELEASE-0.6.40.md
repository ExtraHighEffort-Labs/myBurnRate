# BURNRATE 0.6.40

**Updating from 0.6.39 or earlier**
If Check for updates reports an unexpected redirect, download [the Windows installer](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.40/myBurnRate_0.6.40_x64-setup.exe) and run it once. Managed Python installations can use the signed wheel in this release. Future updates use the new address.

- **Claude Code** now recovers token counts when a copied session reports zeros but preserves a matching, detailed usage record. Each request counts once. BURNRATE rechecks available transcripts on the next scan.
- **Spend** explains when incomplete token counts prevent a subtotal from including every event.
- **Windows updates** and live prices use the new GitHub address. The updater also recognizes older release manifests and still verifies each download.

# Code signing policy

## What is signed

| File | Update signature (minisign) | Windows publisher signature (Authenticode) |
| --- | --- | --- |
| Windows installer | Yes | Not yet |
| `BURNRATE.exe` inside the installer | Covered by the installer's signature | Not yet |
| Python package (wheel) | Yes | Does not apply |

The app checks the update signature before it installs an update. The public key is built into the app. A file that fails the check is not installed.

The Windows publisher signature is missing, so Windows may warn about an unknown publisher. [What the warnings mean](install.md#windows). Before you run a downloaded installer, [check the file](install.md#verify-a-download).

The [release workflow](../.github/workflows/release.yml) has a step for signing through [SignPath Foundation](https://signpath.org/), which signs open-source projects for free with [SignPath.io](https://about.signpath.io/). The step is skipped until signing is set up. When it runs, a person approves every signing request.

## Team roles

| Role | Members |
| --- | --- |
| Committers, reviewers and approvers | [ExtraHighEffort](https://github.com/ExtraHighEffort) |

Everyone else contributes through pull requests, which a committer reviews. An approver must approve each signing request. Everyone with a role uses multi-factor authentication for GitHub and SignPath.

## Privacy and network use

myBurnRate has no analytics and does not send usage records unless the user connects it to a sync server. These requests happen without the user asking for each one:

- **Prices.** The app downloads a price list from GitHub every 15 minutes. It sends its version. `BURNRATE_NO_PRICE_FEED=1` turns this off.
- **Updates.** An installed Windows copy asks GitHub for the latest version after start and then daily. It sends its version. It installs nothing until the user presses a button. `BURNRATE_NO_UPDATE_CHECK=1` turns this off.
- **Microsoft WebView2.** Windows' own browser component draws the window. It can send diagnostic data and SmartScreen checks to Microsoft.

These happen only after the user sets them up: sync to a server the user chooses, and balance or cost checks with a key the user adds.

**Plan limits** need the user's yes on a new installation. The app can ask Z.AI, OpenCode Go or Muse Code how much of the plan is left, with the sign-in that tool saved on the computer. It can also run the `agy` or `traycer` command for the same purpose, with that command's own sign-in. Setup asks once, and each of the five has a switch in **Settings → Sources**. An installation updated from 0.6.42 or earlier, where they were on, keeps them on.

The [privacy page](privacy.md#what-leaves-your-computer) lists every address, what is sent and how to stop it. The installer puts nothing outside the user's own account. [How to remove everything](privacy.md#how-to-wipe).

## What a signed app accepts as an update

Every update must pass the minisign check. The signature also covers the installer's exact file name, so a renamed or swapped file fails.

If the running app has a Windows publisher signature, the new installer must have a valid one from the same publisher. A signed app never replaces itself with an unsigned one. This is a second check, not the main one. All projects signed by SignPath Foundation share one publisher name, so a matching name does not prove that the installer is ours.

To check a download yourself, use the commands in [Verify a download](install.md#verify-a-download).

## Known limits

- The SignPath step signs only the installer. `BURNRATE.exe` inside it stays unsigned unless the configuration below is extended. A local build with a certificate or Azure Trusted Signing signs both.
- `uninstall.exe` is never signed. The installer creates it on the user's computer.

## Setting up signing (maintainers)

Read the [SignPath Foundation terms](https://signpath.org/terms) first. They cover network use, what the installer must show and what the project's home page must say.

1. Apply at <https://signpath.org/apply> for `ExtraHighEffort-Labs/myBurnRate`.
2. In SignPath, create a project with the slug `myBurnRate`. Link the **GitHub.com** trusted build system and install the SignPath GitHub App on the repository.
3. Give the project this artifact configuration. The workflow uploads the installer inside a zip file.

   ```xml
   <?xml version="1.0" encoding="utf-8"?>
   <artifact-configuration xmlns="http://signpath.io/artifact-configuration/v1">
     <zip-file>
       <pe-file path="*-setup.exe">
         <authenticode-sign/>
       </pe-file>
     </zip-file>
   </artifact-configuration>
   ```

4. Create a signing policy, for example `release-signing`, that needs a person's approval. Create a CI user that may submit requests, and an API token for it.
5. In the GitHub repository settings, add the secret `SIGNPATH_API_TOKEN` and the variables `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG` and `SIGNPATH_SIGNING_POLICY_SLUG`. The step runs once `SIGNPATH_ORGANIZATION_ID` is set.
6. Add the credit line from the SignPath terms to this page, and link this page from the README under the words "Code signing policy".

## Signing a local native build

`packaging/build_native.py` signs `BURNRATE.exe` before packaging and the installer after it is built. Set up exactly one method. With none, the build is unsigned and says so. With `--require-signature` it fails instead.

| Method | Variables |
| --- | --- |
| Certificate in the Windows store | `BURNRATE_SIGN_THUMBPRINT` (40 hex characters). Add `BURNRATE_SIGN_MACHINE_STORE=1` for the machine store |
| PFX file | `BURNRATE_SIGN_PFX` and `BURNRATE_SIGN_PFX_PASSWORD` |
| Azure Trusted Signing | `BURNRATE_SIGN_AZURE_DLIB` (path to `Azure.CodeSigning.Dlib.dll`), `BURNRATE_SIGN_AZURE_METADATA` (path to the metadata JSON) and the usual `AZURE_*` sign-in variables |

```powershell
$env:BURNRATE_SIGN_THUMBPRINT = "<thumbprint>"
python packaging/build_native.py --require-installer --require-signature
```

Signatures use SHA-256 and a timestamp, and are checked after signing. `BURNRATE_SIGNTOOL` sets the path to `signtool.exe` if it is not on PATH or in the Windows SDK. `BURNRATE_SIGN_TIMESTAMP_URL` sets another timestamp server. The PFX password is read from the environment only. It is never put on a command line or printed. The PFX is imported for the build, then removed from the certificate store.

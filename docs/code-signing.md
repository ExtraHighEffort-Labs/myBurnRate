# Code signing policy

## What is signed

The Windows installer and the managed Python wheel each carry a **minisign update signature**. myBurnRate checks the signed filename, size, SHA-256 digest and signature with the public key bundled in the app. A failed check stops the update.

**Windows publisher status** — The 0.6.41 installer has no Authenticode signature. Windows may show an unknown publisher. Check [the download and its build provenance](install.md#verify-a-download) before running it.

The [release workflow](../.github/workflows/release.yml) includes optional signing through [SignPath.io](https://about.signpath.io/) and [SignPath Foundation](https://signpath.org/). When configured, a human approves each request. The workflow verifies the returned installer and signs its final bytes with the updater key. The executable inside the installer has a separate signing configuration.

## Team roles

| Role | Members |
| --- | --- |
| Committers, reviewers and approvers (approve each signing request) | [ExtraHighEffort](https://github.com/ExtraHighEffort) |

Everyone else contributes by pull request, reviewed by a committer. Everyone with a role uses multi-factor authentication for GitHub and SignPath.

## Privacy

This program transfers nothing to other networked systems unless the person using it asks, except:

- **Update checks.** An installed native app asks GitHub Releases for `native-latest.json` once after start, then daily (`BURNRATE_NO_UPDATE_CHECK=1` turns it off). No usage data is sent.
- **Connections the person sets up:** a hub they run, provider keys they paste in, and sign-in-reuse switches; each contacts only its own allowlisted host.

The full data flow is in the [privacy notes](privacy.md#update-checks-native-app).

## Setting up signing (maintainers)

1. Apply at <https://signpath.org/apply> for `ExtraHighEffort/myBurnRate`.
2. In SignPath, create project slug `myBurnRate`, link the predefined **GitHub.com** trusted build system, and install the SignPath GitHub App on the repository.
3. Give the project this artifact configuration (the workflow uploads the installer zipped):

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

4. Create a signing policy (for example `release-signing`) that requires manual approval, plus a CI user with submitter rights and an API token.
5. In GitHub repository settings add the secret `SIGNPATH_API_TOKEN` and the variables `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG` (`myBurnRate`) and `SIGNPATH_SIGNING_POLICY_SLUG`. The release signing job runs once `SIGNPATH_ORGANIZATION_ID` is set; until then it is skipped and the installer ships unsigned.

## Signing a local native build

`packaging/build_native.py` signs `BURNRATE.exe` before packaging and the installer after, with `signtool`, when exactly one method below is configured. Signatures use SHA-256 and an RFC 3161 timestamp and are verified afterwards. With none configured the build is unsigned and says so; `--require-signature` makes it fail instead.

| Method | Variables |
| --- | --- |
| Certificate in the Windows store | `BURNRATE_SIGN_THUMBPRINT` (40 hex; `BURNRATE_SIGN_MACHINE_STORE=1` for the machine store) |
| PFX file | `BURNRATE_SIGN_PFX` and `BURNRATE_SIGN_PFX_PASSWORD` |
| Azure Trusted Signing | `BURNRATE_SIGN_AZURE_DLIB` (`Azure.CodeSigning.Dlib.dll`), `BURNRATE_SIGN_AZURE_METADATA` (metadata JSON), plus the usual `AZURE_*` identity variables |

Optional: `BURNRATE_SIGNTOOL` (path to `signtool.exe`; else PATH and the Windows SDK are searched) and `BURNRATE_SIGN_TIMESTAMP_URL`. The PFX password is read from the environment only, never put on a command line or printed; the PFX is imported through PowerShell, used by thumbprint and removed again.

```powershell
$env:BURNRATE_SIGN_THUMBPRINT = "<thumbprint>"
python packaging/build_native.py --require-installer --require-signature
```

## Known limits

- In the SignPath path only the installer is signed; the nested `BURNRATE.exe` is not unless the artifact configuration is extended. A local build with a certificate or Azure Trusted Signing signs both.
- `uninstall.exe` is never signed: NSIS generates it on the user's computer at install time.

## What a signed app accepts as an update

If the running `BURNRATE.exe` is Authenticode-signed, the updater installs only an update whose installer is validly signed by the same publisher, so an update never turns a signed app into an unsigned one. That match is secondary: SignPath Foundation certificates share one subject across projects, so a matching subject does not prove an installer is BURNRATE's. The primary control is the minisign check against the update key pinned in the app, which also binds the signature to the exact installer file name.

To verify a download yourself, see the `gh attestation verify` and `sha256sum -c` commands in the [README](../README.md#install).

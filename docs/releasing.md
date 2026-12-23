# Releasing

This page is for maintainers. GitHub Actions builds every release from a version tag. Nothing is built on a maintainer's computer.

## Branches

- **`prod`** is the default branch. It holds the latest release. It may also hold documentation and metadata changes that do not affect the app.
- **`release/<version>`** is pushed once per release. The hub image is built from it.
- Your own work branch, for example `chore/<version>-release`, holds the release commits. Its pull request goes to `prod`.

Repository rules accept changes to `prod`, and to a `release/*` branch that already exists, only through a pull request with all checks passed. Only an administrator can create, move or delete a `v*` tag.

## Steps

### Prepare

1. Branch from `prod`.
2. If dependencies changed, refresh `uv.lock` and the four exported files. See [dependency locks](../CONTRIBUTING.md#dependency-locks).
3. Set the version in `pyproject.toml` and `spend_app/__init__.py`.
4. Update every version in the documentation. Sentences about what an older version did, such as "0.6.42 or earlier", keep their number:
   - the download links, file names and commands in `README.md` and `docs/install.md`
   - any other page that names the old version. `git grep -n "<old version>" -- README.md docs .github` finds them.

   A test fails if a download link in `README.md`, `docs/install.md` or the release notes points to another version. It does not check plain text or commands.
5. If the live price feed found new prices, run `python scripts/build_price_feed.py --write-cards` and review the change.
6. Write `docs/releases/RELEASE-<version>.md`. It becomes the text of the GitHub release, so use full links.
   - Start with the change people will notice.
   - Say how to update each kind of install, and that a hub comes before the computers that send to it. Say what happens to saved data, how to check the download and what is known not to work.
   - Link the installer and the wheel of this version.
   - Delete the notes of the previous release. They stay on GitHub and in `CHANGELOG.md`.
7. In `CHANGELOG.md`, move the entries under `[Unreleased]` to `## [<version>] - Unreleased`.
8. In `deploy/hub/compose.yaml`, set both hub images to the plain `:<version>` tag, without a digest.
9. In `.github/workflows/install-check.yml`, add an upgrade from the previous version, and put that version in the `update_from` default.

### Build the hub image

10. Commit, then push that commit as `release/<version>`.
11. Run the [Hub image workflow](../.github/workflows/hub-image.yml) by hand on `release/<version>` with `version=<version>`. It publishes `ghcr.io/extrahigheffort-labs/myburnrate-hub:<version>-rc.<run>` for x86-64 and ARM and prints its digest.
12. On your work branch, set both images in `deploy/hub/compose.yaml` to `<version>-rc.<run>@sha256:<digest>`. In `CHANGELOG.md`, replace `Unreleased` with the date. Commit both together. A test refuses a dated changelog without a digest, and a missing digest without `Unreleased`.

`scripts/deploy-prod.ps1 -Version <version> -PrepareCandidate` does steps 10 to 12 from a `release/<version>` branch. Its last push goes to that same branch. If GitHub refuses it, push the commit to your work branch instead.

### Merge and tag

13. Open a pull request to `prod` and wait for the checks. They start when it is no longer a draft. **[Install check](../.github/workflows/install-check.yml)** installs, upgrades and removes the app for real on throwaway computers, with made-up history. GitHub does not require it before a merge, so wait for it yourself, and look at its pictures too.
14. Merge it. Sign the tag `v<version>` on the merge commit with the release signing key and push it.
15. Approve the `release` environment when GitHub asks. Two workflows start from the tag:
    - **Hub image** checks that the candidate still has the digest in `deploy/hub/compose.yaml`. It then publishes the same image as `:<version>` and `:latest` with a build attestation.
    - **[Release](../.github/workflows/release.yml)** builds the installer and the wheel, signs both for updates, and creates a draft release.

If SignPath is set up, someone also has to approve the signing request. See [code signing](code-signing.md#setting-up-signing-maintainers).

### Check the draft

16. Compare the draft with this list. It should have exactly these files:

    | File | What it is |
    | --- | --- |
    | `myBurnRate_<version>_x64-setup.exe` and `.sig` | Windows installer and its update signature |
    | `burnrate-<version>-py3-none-any.whl` and `.sig` | Python package and its update signature |
    | `burnrate-<version>.tar.gz` | Python source package |
    | `install-native.ps1` | PowerShell install helper |
    | `native-latest.json` | What installed copies read to find the update |
    | `icon.ico` | App icon |
    | `SHA256SUMS` | Hashes of the files above |

17. Read the draft's title and text as a new visitor would.
18. Download the installer from the draft and [check it](#check-a-download). Update an older copy on a test computer, and confirm that its history and settings are still there.

### Publish

19. Publish the draft and mark it as the latest release:

    ```sh
    gh release edit v<version> --draft=false --latest
    ```

    Installed copies find it after their next start, within a day, or when someone presses **Check for updates**.
    Then run **Install check** by hand on `prod`. Its "in-app update" jobs start older released versions and let them find, verify and install this one. If one fails, go to [If a release is bad](#if-a-release-is-bad).
20. Open the README and the install page on GitHub. Click each download link and run one check command from the page.
21. Update your own hub, and any hub you run for others, before the computers that send to it. An older hub has no price for new model names. See [running your own hub](self-hosting.md#update-the-hub). From Windows, `scripts/deploy-prod.ps1 -Version <version> -DeployHub -HubHost <ssh host>` checks the tag and both workflows first. Without `-NoPublish` it also publishes the draft.

### If a release is bad

Mark the previous release as the latest, then turn the bad one back into a draft:

```sh
gh release edit v<previous> --latest
gh release edit v<version> --draft
```

Installed copies that already updated stay on the bad version. Fix it in a new version.

## Rules that keep updates working

- **Never mark a release as the latest without `native-latest.json`.** Installed copies would stop finding updates.
- **Never rename a signed file.** The signature includes its file name.
- **Publish from one repository only.** The app and `install-native.ps1` accept two addresses, `ExtraHighEffort/myBurnRate` and `ExtraHighEffort-Labs/myBurnRate`. Releases come from the second. Keep both in the code: the files of 0.6.42 and older name the first.
- **Keep old releases, signatures and hub images.** People on older versions still use them.
- **Never create a repository or fork at `ExtraHighEffort/myBurnRate`.** GitHub would delete the redirects for good, and links in older versions would stop working.
- **Keep the hub images up to 0.6.42** at `ghcr.io/extrahigheffort/myburnrate-hub`. Do not delete that package.

## Hub address in builds

The release workflow sets `BURNRATE_PUBLIC_BUILD=1`, so public files contain no hub address. People set theirs in the app or with `BURNRATE_HUB_URL`.

A private build can include one. Set `BURNRATE_BUILTIN_HUB_URL` to an `https://` address without a path, query or sign-in details.

## The update-signing key

The app and `scripts/install-native.ps1` check updates with an Ed25519 key in minisign format.

- **Private key.** It and its password are repository secrets in GitHub Actions: `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`. They are not secrets of the `release` environment, so that environment's approval does not guard them by itself.
- **Backup.** Keep a copy offline. Without the key, installed copies cannot accept another update and everyone has to install by hand.
- **Public key.** It is in three places: `PUBLIC_KEY_B64` in `spend_app/native_update.py`, and `$MinisignPublicKey` in `scripts/minisign-verify.ps1` and `scripts/install-native.ps1`.
- **Changing it.** Change all three together. Copies with the old public key refuse files signed with the new key.

The app reads `native-latest.json` from the latest release. It installs a file only if the name, version, size, SHA-256 and signature all match. The release is drafted only after both the installer and the wheel are built and signed.

## Check a download

```sh
gh attestation verify <file> --repo ExtraHighEffort-Labs/myBurnRate --source-ref refs/tags/v<version>
sha256sum -c SHA256SUMS --ignore-missing
```

The first command shows that this repository's workflow built the file from the tag. It needs the [GitHub CLI](https://cli.github.com/). Releases up to 0.6.42 were built at the old address. For those, use `--owner ExtraHighEffort --signer-repo ExtraHighEffort/myBurnRate` in place of `--repo`.

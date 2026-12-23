# myBurnRate roadmap

The goal is to answer three questions while you work. How much time is left on a plan? Which tool can cover the next gap? What does each project use?

## Available today

- See usage by project, model and tool. [How costs are calculated](docs/pricing.md#methodology)
- Check plan forecasts from the desktop or mini monitor. [Desktop guide](docs/native-app.md)
- Connect local tools and opt in to account or hub integrations. [Source coverage](docs/providers.md#supported-sources-matrix)
- Install 0.6.42 to accept verified updates from either supported release location. [Release notes](docs/releases/RELEASE-0.6.42.md)

## Next milestone · Keep updates working

Before changing where releases are published, we want existing users to be able to upgrade without losing history or changing installation type.

- Keep the current feed and versioned downloads available to 0.6.40 clients.
- Verify a signed update from the Labs repository on disposable Windows and managed Python installations running 0.6.41 or later.
- Confirm live prices, rollback and manual recovery before changing any public update address.

See the [release checklist](docs/releasing.md#desktop-update-transition) for the acceptance criteria.

## Areas open for feedback

These are topics for discussion, without committed delivery dates.

| Area | What would help |
| --- | --- |
| Forecasts | Examples of a limit that ran out earlier or later than expected, with the window and time zone |
| Provider coverage | A missing tool or model, its public documentation and a small synthetic example |
| Installation | The operating system, installation method and first step that felt unclear |

[Suggest a feature](https://github.com/ExtraHighEffort/myBurnRate/issues/new?template=feature_request.yml) or [report a bug](https://github.com/ExtraHighEffort/myBurnRate/issues/new?template=bug_report.yml). Please leave out private paths, account details and real usage logs.

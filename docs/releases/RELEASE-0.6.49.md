# myBurnRate 0.6.49

In **Spend**, choosing a model you already used now keeps its original API value. If you switch all runs to GPT-6.3 Astra, for example, only the work done by other models changes the estimate.

## What changed

- **What if one model did it all?** now prices each request before adding up costs. A single long prompt can cost more than several shorter prompts with the same total token count.
- The preview uses the selected model's current rates for fresh input, cache reads, cache writes and output. It accounts for one-hour writes where the model prices them separately. Reasoning counts once as part of output.
- Each chart interval reflects the requests in that interval. Use **Customize** to try a share of one model's workload.

The comparison leaves your usage history, plan fees and provider bills unchanged. [Read how the preview works](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.49/docs/native-app.md)

## Get the update

If you run your own hub, [update the hub](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.49/docs/self-hosting.md#update-the-hub) before updating the computers that send to it.

| Installation | Next step |
| --- | --- |
| Installed Windows app on 0.6.41 or newer | Open **Settings → General → Check for updates → Install & restart**. |
| New Windows 10 or 11 installation | [Download the x64 installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.49/myBurnRate_0.6.49_x64-setup.exe). |
| Installed Windows app on 0.6.40 or older | Run the installer over your existing copy. Your history stays. |
| Python 3.12 on Windows or Linux | [Download the wheel](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.49/burnrate-0.6.49-py3-none-any.whl) and install it in your existing environment. |

Portable copies are updated by hand.

## Known limits

- The estimate uses the same tokens. Another model may use more or fewer tokens in practice.
- Models with incomplete token counts or prices keep their original amounts. If an older sync server cannot calculate the preview, Spend shows the original figures until the server is updated.
- The installer is not code-signed, so Windows may warn you. Smart App Control can block installation. [More about Windows warnings](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.49/docs/install.md#windows-warnings)
- The Windows app cannot read tools running inside WSL. The Linux window has fewer features. [Usage limitations](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.49/docs/providers.md#usage-that-is-not-counted)

## Verify the files

The installer and wheel include update signatures. For a manual installation, use the [verification guide](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.49/docs/install.md#verify-a-download) and [SHA256SUMS](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.49/SHA256SUMS).

# BURNRATE 0.6.36

- **Time ranges** now save correctly in the Windows app. The same fix restores requests for Spend summaries and model or tool details.
- **Sign-in** renews automatically on active desktops before a session expires. Temporary network failures during renewal leave the existing session available for retry.
- **Trusted computers** can stay signed in while active when the server administrator enables this option. Password sessions on those computers expire after 90 days of inactivity. Other sessions keep their existing limits.

Update both the desktop and server for trusted computer support. See [Cloud deployment](../cloud-deployment.md#private-cloud-and-trusted-computers) for configuration.

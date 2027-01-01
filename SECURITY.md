# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `3.0.x` (`main`) | Yes |
| `< 3.0.0` | No |

## Core Security Architecture

- **Secret Vault & Encryption:** Broker credentials and OAuth tokens are encrypted at rest using Fernet (`BROKER_MASTER_KEY`). Production startup fails fast when `BROKER_MASTER_KEY` or `JWT_SECRET` is missing or shorter than 16 characters.
- **Zero Committed Secrets:** `.env`, keystores, broker credentials, and SQLite ledgers are strictly excluded from Git.
- **Multi-User Isolation:** Session JWTs, rotating Android OTP sessions, WebSocket channels, chart drawings, and broker sessions are isolated per user ID.
- **Fail-Closed Financial Safety:**
  - `LIVE` real-money execution is disabled by default; accounts operate in `SHADOW`/`DEMO` mode until explicit operator authorization and reconciliation succeed.
  - Risk parameter changes and `FLATTEN_ALL` require two-step confirmation.
  - Startup and reconnect reconciliation halts new entries (`NOT_RECONCILED` / `QUARANTINED_EXPOSURE`) whenever broker state is unavailable or inconsistent.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities, leaked credentials, or execution-safety flaws.

Instead, report vulnerabilities privately via GitHub **Security Advisories** (`Security → Report a vulnerability`) or by contacting the maintainer directly at `IliyaNaghipour` on GitHub. Include:

1. Affected component or endpoint.
2. Steps to reproduce (using `DEMO` or mocked environments only).
3. Potential security or financial impact.

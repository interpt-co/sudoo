# Security Policy

## Reporting a Vulnerability

If you discover a security issue in `sudoo` (such as path traversal in `odoo_read_source`, SQL injection, or snapshot integrity issues), please do **not** open a public GitHub issue.

Email **security@interpt.co** with details and reproduction steps. We will acknowledge receipt within 48 hours and coordinate a fix and advisory.

## Snapshot Integrity

Official Community SQLite v4 snapshots downloaded by `sudoo snapshot pull` are verified against `SHA256SUMS.txt` published alongside each `snapshots-v4` GitHub Release.

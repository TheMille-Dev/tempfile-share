# Security and limitations

TempFile Share is designed for small, controlled deployments. It has not
undergone an independent security audit.

## Trust boundaries

- The server handles plaintext. AES-256-GCM protects file contents and sanitized
  names in SQLite, with separate random nonces and authenticated identifiers,
  expiry times and sizes. This is server-side encryption at rest. The operator
  can read files. Sizes and expiry times remain visible in the database.
- The database stores a SHA-256 digest of each randomly generated 192-bit code.
  Treat links and codes as credentials. URLs can appear in browser history,
  messages, proxies, error logs and monitoring systems. Avoid logging request
  paths and keep the key separate from database backups.
- Keep SECRET_KEY stable. A direct installation with ENCRYPTION_KEY set uses
  that key instead. Both formats require 64 hexadecimal characters. Changing
  the active key makes pending files unreadable.
- A SQLite write transaction reserves a claim, checks expiry and authenticates
  the data before deleting the row. The transaction commits before the HTTP
  response is sent. There is no resume or guarantee of delivery. Recipients
  can retain copies. Restoring an old database can restore consumed links.
- Expired links stop working on lookup. Startup and periodic cleanup remove
  expired rows. Deletion does not guarantee forensic erasure from disks,
  backups, swap or temporary files outside the application.

## Deployment checklist

- Use HTTPS and set BASE_URL to the exact public origin. Verify proxy and
  application logs with a disposable link. Keep the database outside the
  static directory and restrict filesystem permissions.
- Limit access at the network or proxy layer. There is no login. The upload
  limit is ten attempts per minute per immediate client address per process.
  Clients behind the same proxy share this allowance. Forwarded IP headers
  are ignored. Apply additional limits at the edge for public traffic.
- Set conservative memory and disk limits. Each request can hold multiple
  copies of a file in memory. SQLite can retain free pages and use extra
  journal space. The live payload quota does not cap total disk consumption.
- Common executable extensions and some signatures are blocked. No antivirus
  scanning is performed. Treat downloads as untrusted.

## Reporting

Use GitHub private vulnerability reporting if available. Otherwise request
a private contact channel in an issue. Omit real links, keys and file contents.

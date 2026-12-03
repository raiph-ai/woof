# Security

Never submit pairing tokens, authentication files, or conversation transcripts in issues. Report vulnerabilities privately to rp@redcirclestudio.com.

Pairing tokens authorize agent execution. Use SSH tunnels or HTTPS and network restrictions. Do not expose the bridge directly to the Internet. Default is loopback-only. Remote plaintext HTTP requires deliberate opt-in on both ends. TLS validation is mandatory.

The desktop renders bundled UI, not server-provided code. Credentials use OS encryption; no plaintext fallback. The server authenticates all reads/writes, rejects unexpected Host/Origin headers, bounds request sizes, uses exact endpoint allowlists, and does not bypass Hermes approvals.

This is an early community build, not a multi-tenant service. One paired bridge token grants access to the Chat profiles exposed by that bridge and their agent tools; it is not a single-profile credential and has no fine-grained roles. Lookout remains bound to the bridge's configured profile. Barks summarizes the connected provider accounts exposed by the bridge; provider credentials remain on the host. Share the token only with someone trusted to operate all exposed profiles. Rotate by stopping the bridge, removing its token file, restarting, and reconnecting clients. Existing browser cookies also expire on server restart.

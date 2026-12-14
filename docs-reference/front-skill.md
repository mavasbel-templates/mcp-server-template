# Front-skill wiring (`UC-UX-01`)

Both `typescript-template` and `vite-template` (and this server template's docs)
use the same wiring.

## Supported path

```sh
uipro init --ai opencode
```

Run it in a fresh clone. It must exit 0 and create the local skill files. The
command is documented so a consumer can verify it before publishing.

## Offline fallback

If `uipro` is not installed or the network is unavailable, the fallback is the
vendored copy documented in the template's `docs-reference/` directory. State
which path was used; do not claim the upstream command ran when it did not.

## Gate

`UC-UX-01`: either the CLI is present and exits 0, or the vendored fallback is
documented and present. Missing both blocks publish.

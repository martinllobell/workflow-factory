# The Blood trial

Blood 0.0.26 on Linux, 2026-12-28. A small program apart from this repository: it reads a ledger like the one here, adds
up each stage, starts `git` and `claude`, and calls a local HTTP server and an HTTPS one.

| Question | Result |
|---|---|
| Can an agent write it? | Yes. The tests passed the first time, with the skill and docs that come with the toolchain |
| Does it build? | Yes: 2.2 s, one 0.7 MB file with nothing else to install |
| JSON, processes | Yes, both |
| HTTP to a local server, HTTPS to a public one | Yes (200 and 401 without a key), with 5 more packages |
| Permissions per package | Good: each dependency has to declare that it uses the network, files or processes |
| Size | 261 MB of toolchain and 131 MB of cache |
| Stability | No. It is pre-alpha, promises no compatibility before 1.0 and says its TLS has not been audited. 0.0.26 alone changes the meaning of one pattern without an error |

**Decision:** good for small tools to get to know it, not as a base. Look again when there is a 1.0, or when `wf` needs to
be a single file that people download.

# Security policy

## Supported versions

Security fixes go into the latest minor release.

## Reporting a vulnerability

Please **do not** open a public issue. Use
[GitHub private vulnerability reporting](https://github.com/parthkhxndelwal/sora-agent/security/advisories/new).
You will get an acknowledgement within a few days and a fix or mitigation plan as soon as the
issue is confirmed.

## Things worth knowing

* sora sends document text, or page images for scans, to the model backend you configure.
  Choose that backend with your data's sensitivity in mind.
* The spawned `opencode serve` listens on `127.0.0.1` only, uses the per-run password OpenCode
  generates, runs in an empty temporary directory, and image sessions deny every tool permission.
* YAML / expression rules are parsed with an allow-list: no attribute access, subscripts,
  lambdas, imports or arbitrary calls. Treat rule files as code anyway and review them.

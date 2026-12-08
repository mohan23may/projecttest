# Developer portal

Everything a customer needs to automate the platform from code (programme work package C.10). The pages are plain
Markdown so any static-site generator (MkDocs, Docusaurus) can publish them; the navigation order is the list below.

1. [Getting started](getting-started.md): from a token to a deployed model answering requests, in five minutes.
2. [Authentication](auth.md): console tokens, project API keys, roles, and how each tool reads them.
3. [API reference](../api/README.md): conventions, errors, pagination, versioning and deprecation;
   [`openapi.json`](../api/openapi.json) for the full reference.
4. [Python SDK](sdk.md): `sdk/python`, typed, `httpx` only.
5. [CLI](cli.md): `aicloud`, JSON or table output.
6. [OpenTofu / Terraform provider](provider.md): `terraform-provider/`, resources and data sources.
7. [Examples](examples.md): full deployment with each tool, batch inference, Slurm, bare metal.

What is real and what is a mock: the tools talk to the real API. On a development API (`AUTH_MODE=mock`) every
system behind it (serving, gateway, Rafay, bare-metal lifecycle, Slurm) is a mock, so a "deployed" model answers with
`Mock reply ...`. See `docs/PROGRAMME-STATUS.md`.

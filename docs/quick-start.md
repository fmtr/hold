# Quick Start

## Create a settings file

Download or copy [`settings.example.yaml`](settings.example.yaml) into your
working directory as `settings.yaml`. At minimum, check the server address and
replace the example local resolver addresses with resolvers reachable from your
network.

## Run

`hold` requires Python 3.14 or newer. Until it is available from PyPI, use the
[GitHub repository](https://github.com/fmtr/hold). With
[uv](https://docs.astral.sh/uv/), installation and launch from the repository is
a single command:

```console
uvx --no-sources --from "git+https://github.com/fmtr/hold.git" hold --config ./settings.yaml
```

`hold` listens for DNS queries on `server.host` and `server.port`. DNS uses port
53 by default, which normally requires additional privileges. See
[Running on port 53](settings.md#running-on-port-53), or override the configured
port for an initial test. The `--server` value is merged over the YAML settings:

```console
uvx --no-sources --from "git+https://github.com/fmtr/hold.git" hold --config ./settings.yaml --server '{"port":5353}'
```

Query it with `dig`:

```console
dig @127.0.0.1 -p 5353 api.service A
```

To serve other devices, set `server.host` to this machine's LAN IP and restart
`hold`. Point those devices at that IP for DNS. Leave `api.host` at its default
to keep the control API local. Binding directly to port 53 and installing `hold` as a service are
host-specific deployment tasks.

## Next steps

- Read [Settings](settings.md) to configure blocking and upstream resolvers.
- Read [Blocking](blocking.md) for blocklists and response-chain inspection.
- Read [Rewrite Rules](rewrite-rules.md) to build recursive name mappings and
  split-DNS routing.
- Read [Control API](api.md) before enabling remote administration.

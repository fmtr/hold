# Control API

`hold` launches an HTTP control API alongside the DNS server. The API listens
on `127.0.0.1` by default, independently of the DNS `server.host` setting.
Open `http://127.0.0.1:8004/` (`9004` in development mode) on the same host
to use the interactive docs. The following endpoints accept `POST` requests:

| Endpoint | Action |
| --- | --- |
| `/cache/clear` | Clear cached DNS responses. |
| `/blocking/refresh` | Discard the cached download, fetch the blocklist again, and clear cached DNS responses. |
| `/blocking/toggle` | Enable or disable blocking and clear cached DNS responses. |

!!! warning "No built-in security"

    The API has no built-in authentication or authorization. Do not expose it
    directly to an untrusted network. If remote access is required, put it behind
    a suitably configured reverse proxy that adds authentication, access control,
    and transport security.

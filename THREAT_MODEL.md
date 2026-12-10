# Threat Model

> [!NOTE]
> This threat model is under active development and may change.

This document defines the security boundaries, assumptions, and primary threats
for `httpx2` and `httpcore2`. It guides how we review changes and triage
security reports versus regular bugs.

## Scope

This threat model covers:

* Code shipped in the `httpx2` and `httpcore2` packages.
* HTTP/1.1, HTTP/2, SSE, and WebSocket client handling, sync and async.
* TLS verification, HTTP and SOCKS proxy handling, connection pooling,
  redirects, cookies, authentication, multipart encoding, and response decoding.
* Default security settings, including opt-in features such as
  `follow_redirects=True` and `http2=True`.

This threat model does **not** cover:

* Application-level SSRF filtering or validation of user-supplied URLs, headers,
  or multipart filenames and field names.
* Insecure configurations chosen by the caller: disabling TLS verification
  (`verify=False`), sharing a mutable `SSLContext` across clients with
  different client certificates, or relying on deprecated options.
* Sharing a live client or connection pool across `os.fork()`.
* Unwrapped exceptions from malformed server or proxy responses (such as
  `ValueError` or raw `h2`, `socksio`, or `anyio` errors) instead of
  `httpx2.HTTPError`, unless they also cause a deadlock, leak, or security
  bypass.
* Bounded constant-factor memory or CPU overhead where configured limits and
  timeouts still apply.
* Issues restricted to the optional `httpx2` command-line tool (such as syntax
  highlighting).
* Attacks requiring a compromised unconstrained root CA key or local system
  access.

## Assets

When used with default security settings, `httpx2` helps protect:

* **Credentials and session state:** `Authorization` headers, `auth=`
  credentials, `.netrc` secrets, client certificates, and cookies.
* **Transport confidentiality and integrity:** TLS encryption, certificate chain
  and hostname verification, and CA name constraints.
* **Request and routing integrity:** Exact target host, scheme, port, and
  request framing intended by the caller.
* **Client availability:** Process responsiveness, bounded resource usage under
  configured limits, and timeout enforcement against hostile peers.

## Trust Boundaries

`httpx2` sits between trusted application code and untrusted network peers.

* **Trusted:** The calling application, its code and client configuration
  (`Client`/`AsyncClient` options, `SSLContext`, proxies, mounts, event hooks),
  and environment variables (`HTTP_PROXY`, `NO_PROXY`, `.netrc`, `SSL_CERT_FILE`)
  when `trust_env=True`.
* **Untrusted:** Remote HTTP, HTTP/2, and WebSocket servers; HTTP and SOCKS
  proxies; redirect targets; response headers, bodies, cookies, `Link` headers,
  and authentication challenges.
* **Network observers:** Passive or on-path attackers able to observe, drop,
  delay, or tamper with traffic.

## Security Assumptions

* Applications keep TLS verification enabled and do not share a mutable
  `SSLContext` across clients with different client certificates.
* Applications validate untrusted URLs, headers, and multipart inputs before
  passing them to `httpx2`.
* Applications set `trust_env=False` if environment variables are untrusted.
* Applications do not share live clients across `os.fork()`.
* Underlying TLS, DNS, and OS networking libraries (OpenSSL, `truststore`,
  `certifi`, `h2`, `h11`, `socksio`, `anyio`, `trio`) are kept up to date.

## Attack Surfaces and Mitigations

### TLS and Proxies

* **Threats:** Certificate or hostname spoofing, CA name-constraint bypass,
  downgrade to plaintext over HTTP/SOCKS proxies (including `wss://`).
* **Guarantees:** Default SSL contexts enforce certificate, hostname, and CA
  name-constraint checks for `https://` and `wss://`, including through HTTP and
  SOCKS proxies.

### URLs, Routing, and Redirects

* **Threats:** URL authority parsing differentials (RFC 3986 violations),
  `mounts`/`NO_PROXY` host-matching bypasses, response `Link` header injection,
  and cross-origin credential or cookie leaks on redirects.
* **Guarantees:** URL authority parsing rejects ambiguous forms that route to a
  different host than RFC 3986 specifies; `mounts` and `NO_PROXY` match hosts
  strictly; `Response.links` does not let parameters overwrite the target URL;
  `Authorization`, auth credentials, and cookies do not leak across origins
  (scheme, host, port).

### Protocol Framing and Parsing

* **Threats:** Header injection, HTTP request smuggling, conflicting
  `Content-Length`/`Transfer-Encoding`, multipart header injection.
* **Guarantees:** Request headers, framing, and multipart boundaries are
  validated to prevent injection and smuggling.

### Resource Limits, Concurrency, and HTTP/2

* **Threats:** Unbounded memory amplification (decompression bombs, cookie jar
  growth), superlinear CPU exhaustion (such as uncapped HPACK tables or
  quadratic buffering), and deadlocks or hangs past configured timeouts.
* **Guarantees:** Remote peers cannot bypass configured limits to cause
  unbounded memory/CPU exhaustion or permanently deadlock a client past its
  timeouts.

## Reporting Security Issues

Please do not report suspected security vulnerabilities in public issues.
Report them privately through [GitHub Security Advisories](https://github.com/pydantic/httpx2/security/advisories/new).
File regular bugs as standard GitHub issues.

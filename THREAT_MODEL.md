# Threat Model

> [!NOTE]
> This threat model is under active development and may change.

This document defines the security boundaries, assumptions, and primary threats for `httpx2` and `httpcore2`. It guides
how we review changes and triage security reports versus regular bugs.

## Scope

This threat model covers:

* Code shipped in the `httpx2` and `httpcore2` packages.
* HTTP/1.1, HTTP/2, SSE, and WebSocket client handling, sync and async.
* TLS verification, HTTP and SOCKS proxy handling, connection pooling, redirects, cookies, authentication, multipart
  encoding, and response decoding.
* Default security settings, including opt-in features such as `follow_redirects=True` and `http2=True`.

This threat model does **not** cover:

* Application-level SSRF filtering or validation of user-supplied URLs, headers, or multipart inputs.
* Insecure configurations chosen by the caller, such as disabling TLS verification (`verify=False`), sharing a mutable
  `SSLContext` across clients with different security requirements, or relying on deprecated options.
* Sharing a live client or connection pool across `os.fork()`.
* Unwrapped exceptions from malformed server or proxy responses instead of `httpx2.HTTPError`, unless they also cause a
  deadlock, leak, or security bypass.
* Bounded constant-factor memory or CPU overhead where configured limits and timeouts still apply.
* Issues restricted to the optional `httpx2` command-line tool.
* Attacks requiring a compromised unconstrained root CA key or local system access.

## Assets

When used with default security settings, `httpx2` helps protect:

* **Credentials and session state:** `Authorization` headers, `auth=` credentials, `.netrc` secrets, client
  certificates, and cookies.
* **Transport confidentiality and integrity:** TLS encryption and certificate/hostname verification.
* **Request and routing integrity:** Exact target host, scheme, port, and request framing intended by the caller.
* **Client availability:** Process responsiveness, bounded resource usage under configured limits, and timeout
  enforcement against hostile peers.

## Trust Boundaries

`httpx2` sits between trusted application code and untrusted network peers.

* **Trusted:** The calling application, its code and client configuration (`Client`/`AsyncClient` options, `SSLContext`,
  proxies, mounts, event hooks), and environment variables (`HTTP_PROXY`, `NO_PROXY`, `.netrc`, `SSL_CERT_FILE`) when
  `trust_env=True`.
* **Untrusted:** Remote HTTP, HTTP/2, and WebSocket servers; HTTP and SOCKS proxies; redirect targets; response headers,
  bodies, cookies, and authentication challenges.
* **Network observers:** Passive or on-path attackers able to observe, drop, delay, or tamper with traffic.

## Security Assumptions

* Applications keep TLS verification enabled and do not share a mutable `SSLContext` across clients with different
  security requirements.
* Applications validate untrusted URLs, headers, and multipart inputs before passing them to `httpx2`.
* Applications stream or bound untrusted response bodies and enforce overall request deadlines when needed.
* Applications set `trust_env=False` if environment variables are untrusted.
* Applications do not share live clients across `os.fork()`.
* Underlying TLS, DNS, and OS networking libraries (OpenSSL, `truststore`, `certifi`, `h2`, `h11`, `socksio`, `anyio`,
  `trio`) are kept up to date.

## Attack Surfaces and Mitigations

### TLS and Proxies

* **Threats:** Certificate or hostname spoofing, trust policy bypasses, or downgrade to plaintext over HTTP and SOCKS
  proxies (including `wss://`).
* **Security goals:** Default SSL contexts enforce TLS certificate and hostname verification for `https://` and
  `wss://`, including through HTTP and SOCKS proxies.

### URLs, Routing, and Redirects

* **Threats:** URL and response-header parsing differentials, transport/proxy routing bypasses, and credential or cookie
  exposure on redirects.
* **Security goals:** URL parsing follows RFC 3986 without silently routing to an unintended host; transport and proxy
  routing rules match hosts strictly; `Authorization` headers are stripped on cross-origin redirects (preserving
  same-host HTTP:80-to-HTTPS:443 upgrades); cookies follow cookie-jar domain, path, and `Secure` rules rather than
  port-based origin isolation.

### Protocol Framing and Parsing

* **Threats:** Header injection, HTTP request smuggling, and multipart boundary or header injection.
* **Security goals:** Request headers and framing are validated to prevent injection and smuggling; multipart field
  parameters and part headers are escaped or validated.

### Resource Limits, Concurrency, and HTTP/2

* **Threats:** Unbounded memory amplification, superlinear CPU exhaustion, and deadlocks or hangs past configured
  timeouts.
* **Security goals:** Configured connection limits and per-read timeouts are enforced against hostile peers, preventing
  disproportionate resource amplification or permanent deadlocks. Total response-body size and overall transfer duration
  are not capped by default; callers must stream or bound untrusted bodies.

## Reporting Security Issues

Please do not report suspected security vulnerabilities in public issues. Report them privately through
[GitHub Security Advisories](https://github.com/pydantic/httpx2/security/advisories/new). File regular bugs as standard
GitHub issues.

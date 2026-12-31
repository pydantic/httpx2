---
description: "Control the HTTPX2 connection pool in Python with httpx2.Limits: the maximum connections, keep-alive connections, and how long idle ones stay open."
---

You can control the connection pool size using the `limits` keyword
argument on the client. It takes instances of `httpx2.Limits` which define:

- `max_keepalive_connections`, number of allowable keep-alive connections, or `None` to always
allow. (Defaults 20)
- `max_connections`, maximum number of allowable connections, or `None` for no limits.
(Default 100)
- `keepalive_expiry`, time limit on idle keep-alive connections in seconds, or `None` for no limits. (Default 5)

```python
limits = httpx2.Limits(max_keepalive_connections=5, max_connections=10)
client = httpx2.Client(limits=limits)
```

To override a single setting while keeping the library defaults for the rest, use `dataclasses.replace()` with `httpx2.DEFAULT_LIMITS`:

```python
import dataclasses

limits = dataclasses.replace(httpx2.DEFAULT_LIMITS, keepalive_expiry=30.0)
client = httpx2.Client(limits=limits)
```
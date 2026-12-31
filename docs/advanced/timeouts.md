---
description: "Set, change, or disable HTTPX2 timeouts for one request or a whole client, and tune the connect, read, write, and pool timeouts separately in Python."
---

HTTPX is careful to enforce timeouts everywhere by default.

The default behavior is to raise a `TimeoutException` after 5 seconds of
network inactivity.

## Setting and disabling timeouts

You can set timeouts for an individual request:

```python
# Using the top-level API:
httpx2.get('http://example.com/api/v1/example', timeout=10.0)

# Using a client instance:
with httpx2.Client() as client:
    client.get("http://example.com/api/v1/example", timeout=10.0)
```

Or disable timeouts for an individual request:

```python
# Using the top-level API:
httpx2.get('http://example.com/api/v1/example', timeout=None)

# Using a client instance:
with httpx2.Client() as client:
    client.get("http://example.com/api/v1/example", timeout=None)
```

## Setting a default timeout on a client

You can set a timeout on a client instance, which results in the given
`timeout` being used as the default for requests made with this client:

```python
client = httpx2.Client()              # Use a default 5s timeout everywhere.
client = httpx2.Client(timeout=10.0)  # Use a default 10s timeout everywhere.
client = httpx2.Client(timeout=None)  # Disable all timeouts by default.
```

## Fine tuning the configuration

HTTPX also allows you to specify the timeout behavior in more fine grained detail.

There are four different types of timeouts that may occur. These are **connect**,
**read**, **write**, and **pool** timeouts.

* The **connect** timeout specifies the maximum amount of time to wait until
a socket connection to the requested host is established. If HTTPX is unable to connect
within this time frame, a `ConnectTimeout` exception is raised.
* The **read** timeout specifies the maximum duration to wait for a chunk of
data to be received (for example, a chunk of the response body). If HTTPX is
unable to receive data within this time frame, a `ReadTimeout` exception is raised.
* The **write** timeout specifies the maximum duration to wait for a chunk of
data to be sent (for example, a chunk of the request body). If HTTPX is unable
to send data within this time frame, a `WriteTimeout` exception is raised.
* The **pool** timeout specifies the maximum duration to wait for acquiring
a connection from the connection pool. If HTTPX is unable to acquire a connection
within this time frame, a `PoolTimeout` exception is raised. A related
configuration here is the maximum number of allowable connections in the
connection pool, which is configured by the `limits` argument.

You can configure the timeout behavior for any of these values...

```python
# A client with a 60s timeout for connecting, and a 10s timeout elsewhere.
timeout = httpx2.Timeout(10.0, connect=60.0)
client = httpx2.Client(timeout=timeout)

response = client.get('http://example.com/')
```

To override a single timeout while keeping the library defaults for the rest, use `dataclasses.replace()` with `httpx2.DEFAULT_TIMEOUT`:

```python
import dataclasses

timeout = dataclasses.replace(httpx2.DEFAULT_TIMEOUT, read=30.0)
client = httpx2.Client(timeout=timeout)
```
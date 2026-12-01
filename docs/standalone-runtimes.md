# Web servers for plain Python and framework apps

Ship installs the web server selected in `ship.json` and starts your app on
`0.0.0.0:8000` inside the container. Use `ship init --server NAME` to choose
a server. The host port is controlled by `APP_PORT` when the app's HTTP
endpoint is published. `ship up` prints the local URL when it is ready.

| Server | Ship option | Interface | Suggested use |
|---|---|---|---|
| Uvicorn | `uvicorn` | ASGI | Default recommendation for ASGI |
| Hypercorn | `hypercorn` | ASGI | FastAPI, Django ASGI and other ASGI callables |
| Gunicorn | `gunicorn` | WSGI | Default recommendation for WSGI |
| Granian | `granian` | ASGI and WSGI | Ship selects the interface from your app |

## Plain ASGI

Save this example as `main.py`. The app handles ASGI startup and shutdown,
then returns a plain-text response for HTTP requests.

```python
async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return

    if scope["type"] == "http":
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"text/plain; charset=utf-8")],
        })
        await send({"type": "http.response.body", "body": b"Hello from ASGI\n"})
```

```sh
ship init -n --framework generic --app main:app --server hypercorn
ship up
```

Select `uvicorn` or `granian` to run the same app on a different server.
Ship uses a three-argument async callable to recognize a plain ASGI app.

## Plain WSGI

Save this example as `wsgi.py`.

```python
def application(environ, start_response):
    body = b"Hello from WSGI\n"
    start_response("200 OK", [
        ("Content-Type", "text/plain; charset=utf-8"),
        ("Content-Length", str(len(body))),
    ])
    return [body]
```

```sh
ship init -n --framework generic --app wsgi:application --server gunicorn
ship up
```

Choose `granian` to run the same WSGI app with Granian. For these plain
examples, your project can start with just the Python file. Ship adds the
selected server to the image.

## Framework entry points

Declare your framework in `pyproject.toml` or `requirements.txt`. Choose
the target that matches the interface you want.

| Framework | Example app target | Servers available in Ship |
|---|---|---|
| FastAPI | `main:app` | Uvicorn, Granian, Hypercorn |
| Django (ASGI) | `project.asgi:application` | Uvicorn, Granian, Hypercorn |
| Django (WSGI) | `project.wsgi:application` | Gunicorn, Granian |
| Flask | `app:app` or `app:create_app()` | Gunicorn, Granian |

Quote targets that contain parentheses at the shell, for example
`ship init -n --framework flask --app 'app:create_app()' --server granian`.
Run `ship manage migrate` after startup if your Django app needs migrations.

## Development and production

All four servers use reload in development. To apply a server change locally,
rerun `ship up` after changing the selection. Run `ship down` to stop the
development stack.

In production, Uvicorn and Gunicorn read `WEB_CONCURRENCY` and
`FORWARDED_ALLOW_IPS`. Ship enables Uvicorn's proxy header handling.
Granian reads `GRANIAN_WORKERS` and its other `GRANIAN_*` settings. Put
server settings in `.env.production` and configure trusted proxy addresses
for your deployment. See [Production releases](../README.md#production-releases).

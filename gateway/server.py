"""Single-process gateway entry point for the production container."""

import asyncio

import uvicorn

from gateway.main import app


class GatewayServer(uvicorn.Server):
    def handle_exit(self, sig, frame):
        # Stop admission immediately, before Uvicorn's next event-loop tick.
        app.state.draining = True
        super().handle_exit(sig, frame)

    async def shutdown(self, sockets=None):
        app.state.draining = True
        # Remain reachable briefly so probes and late arrivals see the drain.
        if not self.force_exit:
            await asyncio.sleep(3)
        await super().shutdown(sockets=sockets)


def run():
    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=8000,
        proxy_headers=False,
        access_log=False,
        timeout_graceful_shutdown=12,
        lifespan="on",
    )
    GatewayServer(config).run()


if __name__ == "__main__":
    run()

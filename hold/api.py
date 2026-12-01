from __future__ import annotations

import asyncio
from functools import cached_property
from typing import TYPE_CHECKING

from corio import api, env
from corio.constants import Constants
from hold.obs import logger
from hold.paths import paths

if TYPE_CHECKING:
    from hold.settings import Settings


class DnsApi(api.Base):
    TITLE = f'{paths.name} control API'
    URL_DOCS = '/'
    PORT = api.Base.PORT + paths.metadata.port + (1000*int(env.IS_DEV))

    def __init__(self, settings: Settings):
        super().__init__(host=settings.api.host, port=settings.api.port)
        self.dns_server = settings.server

    @cached_property
    def ENDPOINTS(self):
        """

        DNS API endpoint classes.

        """
        return [CacheClear, ToggleBlocking, RefreshBlocklist]

    async def launch(self):
        logger.info(self.message)
        await self.server.serve()

    async def load_blocklist(self) -> int:
        """Load the cached blocklist only after DNS is available for cold starts."""
        await self.dns_server.wait_started()
        with logger.span(f'Loading blocklist...'):
            return await asyncio.to_thread(self.dns_server.rewriter.refresh_blocklist)

    async def start(self):
        await asyncio.gather(
            self.launch(),
            self.dns_server.start(),
            self.load_blocklist(),
        )


class PostEndpoint(api.endpoint.API):
    @property
    def method(self):
        return self.api.app.post


class CacheClear(PostEndpoint):
    """

    Clear DNS cache.

    """

    PATH = '/cache/clear'
    TAGS = 'cache'

    async def run(self) -> int:
        with logger.span(f'Clearing cache...'):
            length = len(self.api.dns_server.cache.keys())
            self.api.dns_server.cache.clear()

        return length


class ToggleBlocking(PostEndpoint):
    """

    Toggle Ad Blocking.

    """

    PATH = '/blocking/toggle'
    TAGS = 'blocking'

    async def run(self) -> bool:
        current = self.api.dns_server.is_block_enabled
        new = not current
        with logger.span(f'Toggling blocking {current} {Constants.ARROW} {new}...'):
            self.api.dns_server.is_block_enabled = new
            self.api.dns_server.cache.clear()

        return new


class RefreshBlocklist(PostEndpoint):
    """

    Refresh Ad Blocking blocklist.

    """

    PATH = '/blocking/refresh'
    TAGS = 'blocking'

    async def run(self) -> int:
        with logger.span(f'Refreshing blocklist...'):
            length = await asyncio.to_thread(
                self.api.dns_server.rewriter.refresh_blocklist,
                clear=True,
            )
            self.api.dns_server.cache.clear()

        return length

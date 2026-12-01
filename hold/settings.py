from dataclasses import dataclass
from functools import cached_property

import corio
from corio import caching, sets, Path

from hold.constants import LOOPBACK_HOST
from hold.paths import paths
from hold.proxy import AdBlockDoHProxy


@dataclass(frozen=True)
class APISettings:
    host: str = LOOPBACK_HOST
    port: int | None = None


class Settings(sets.Base,cli_parse_args=True):
    paths = paths
    cache: Path|None=paths.cache
    server: AdBlockDoHProxy
    api: APISettings = APISettings()

    @cached_property
    def disk(self):
        return caching.Disk(self.cache)

    async def run(self):
        await super().run()

        from corio import debug
        debug.trace()
        from hold.obs import logger
        from hold.paths import paths

        self.server.rewriter.blocklist.disk = self.disk

        logger.info(f'Launching {paths.name} {paths.metadata.version=} {corio.get_version()=} from entrypoint.')
        logger.debug(f'{paths.settings.exists()=} {str(paths.settings)=}')

        logger.info(f'Launching server...')
        from hold.api import DnsApi

        try:
            await DnsApi(self).start()
        except KeyboardInterrupt:
            logger.info(f'Closed {paths.name}.')

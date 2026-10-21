"""UDP listener for NMEA sentences broadcast on the ship network."""

import asyncio
import logging

from modcruise.feed import PositionRecord
from modcruise.feed.nmea import Merger

log = logging.getLogger("modcruise.feed")


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, merger: Merger, queue: asyncio.Queue) -> None:
        self.merger = merger
        self.queue = queue

    def datagram_received(self, data: bytes, addr) -> None:
        for line in data.decode("ascii", errors="replace").splitlines():
            rec = self.merger.feed(line)
            if rec is not None:
                self.queue.put_nowait(rec)

    def connection_lost(self, exc: Exception | None) -> None:
        # hand the loss to the consumer so it rebinds instead of waiting forever
        self.queue.put_nowait(exc or ConnectionError("udp endpoint closed"))


class UdpFeed:
    """Async iterator of records from NMEA datagrams on ``host:port``.

    ``port`` is the bound port once the endpoint exists (useful with port 0).
    """

    def __init__(self, host: str, port: int, sentences: list[str]) -> None:
        self.host = host
        self.port = port
        self.sentences = sentences
        self._queue: asyncio.Queue | None = None
        self._transport = None

    async def _open(self) -> None:
        loop = asyncio.get_running_loop()
        # one queue per bind: closing a transport queues a ConnectionError from its
        # connection_lost on the next loop tick, and a shared queue handed that stale
        # error to the rebound socket, which raised again at once
        self._queue = asyncio.Queue()
        self._transport, _ = await loop.create_datagram_endpoint(
            lambda: _Protocol(Merger(self.sentences), self._queue),
            local_addr=(self.host, self.port),
        )
        self.port = self._transport.get_extra_info("sockname")[1]
        log.info("udp feed listening on %s:%d", self.host, self.port)

    def __aiter__(self) -> "UdpFeed":
        return self

    async def __anext__(self) -> PositionRecord:
        if self._transport is None:
            await self._open()
        item = await self._queue.get()
        if isinstance(item, BaseException):
            self._transport.close()
            self._transport = None  # the next iteration binds again
            raise item
        return item

    async def aclose(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None


def listen(host: str, port: int, sentences: list[str]) -> UdpFeed:
    """Bind ``host:port`` on first iteration and yield merged position records."""
    return UdpFeed(host, port, sentences)

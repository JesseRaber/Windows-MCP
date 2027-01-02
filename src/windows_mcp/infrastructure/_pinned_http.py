"""Connection pinning for outbound requests, loaded only on demand."""

from requests.adapters import DEFAULT_POOLBLOCK, HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.poolmanager import PoolManager


class _PinnedConnectionMixin:
    """Connect to a pre-validated address instead of re-resolving the hostname.

    urllib3 takes the Host header and the TLS server name from the same
    attribute it resolves, so the pin is applied only around the socket
    connect and reverted immediately after. The handshake that follows still
    presents — and validates — the original hostname.
    """

    def __init__(self, *args, pinned_ip: str | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._pinned_ip = pinned_ip

    def _new_conn(self):
        if not self._pinned_ip:
            return super()._new_conn()
        hostname = self._dns_host
        self._dns_host = self._pinned_ip
        try:
            return super()._new_conn()
        finally:
            self._dns_host = hostname


class _PinnedHTTPConnection(_PinnedConnectionMixin, HTTPConnection):
    pass


class _PinnedHTTPSConnection(_PinnedConnectionMixin, HTTPSConnection):
    pass


class _PinnedHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = _PinnedHTTPConnection


class _PinnedHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _PinnedHTTPSConnection


class _PinnedPoolManager(PoolManager):
    """Pool manager whose pools dial one pre-validated address.

    The pin is attached to each pool after it is built rather than passed in
    as a pool argument: urllib3 turns pool arguments into a fixed-shape pool
    key and rejects names it does not know.
    """

    def __init__(self, pinned_ip: str, **kwargs) -> None:
        self._pinned_ip = pinned_ip
        super().__init__(**kwargs)
        self.pool_classes_by_scheme = {
            "http": _PinnedHTTPConnectionPool,
            "https": _PinnedHTTPSConnectionPool,
        }

    def _new_pool(self, scheme, host, port, request_context=None):
        pool = super()._new_pool(scheme, host, port, request_context)
        pool.conn_kw["pinned_ip"] = self._pinned_ip
        return pool


class _PinnedIPAdapter(HTTPAdapter):
    """Requests adapter that routes every connection to one validated address."""

    def __init__(self, pinned_ip: str) -> None:
        self._pinned_ip = pinned_ip
        super().__init__()

    def init_poolmanager(
        self, connections: int, maxsize: int, block: bool = DEFAULT_POOLBLOCK, **pool_kwargs
    ) -> None:
        # Let requests record its own pool bookkeeping, then swap in the
        # manager that applies the pin.
        super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)
        self.poolmanager = _PinnedPoolManager(
            self._pinned_ip,
            num_pools=connections,
            maxsize=maxsize,
            block=block,
            **pool_kwargs,
        )

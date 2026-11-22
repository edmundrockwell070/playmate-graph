"""A closed HBase Thrift socket must not break tag loading."""

import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ["DATA_MODE"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from data_source import HBaseSource

try:
    from thriftpy2.transport.base import TTransportException
except ImportError:
    TTransportException = None


@unittest.skipIf(TTransportException is None, "thriftpy2 is only installed in the WSL HBase environment")
class HBaseReconnectTests(unittest.TestCase):
    def test_top_tags_reconnects_after_closed_socket(self):
        class FakeConnection:
            def __init__(self, fail=False):
                self.fail = fail
                self.closed = False

            def table(self, _name):
                return self

            def scan(self, **_kwargs):
                if self.fail:
                    raise TTransportException(type=TTransportException.END_OF_FILE,
                                              message="TSocket read 0 bytes")
                return iter([(b"tag#Action", {b"info:name": b"Action",
                                                b"stat:degree": b"42"})])

            def close(self):
                self.closed = True

        first, second = FakeConnection(fail=True), FakeConnection()
        source = HBaseSource.__new__(HBaseSource)
        source._connections = SimpleNamespace(conn=first)

        def connection(instance):
            if instance._connections.conn is None:
                instance._connections.conn = second
            return instance._connections.conn

        with patch.object(HBaseSource, "_connection", connection):
            tags = source.top_tags(10)
        self.assertEqual(tags, [{"tag": "Action", "df": 42}])
        self.assertTrue(first.closed)
        self.assertIs(source._connections.conn, second)


if __name__ == "__main__":
    unittest.main()

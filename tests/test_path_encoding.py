"""Offline tests for caller-supplied values placed in the request path.

The requests are prepared by the real HTTP client and intercepted right before
they are sent, so the tests see the path after the client has normalized it.
"""

import json
from urllib.parse import urlsplit

import pytest
from requests.adapters import BaseAdapter

from arango import ArangoClient
from arango.cursor import Cursor
from arango.exceptions import DocumentParseError, PathParameterError
from arango.job import AsyncJob
from arango.utils import encode_path_param

# A value which changes the request unless it is encoded, and its encoded form.
RAW = "../a%2e?b#c"
ENC = "..%2Fa%252e%3Fb%23c"


class Intercepted(Exception):
    """Raised instead of sending the request."""

    def __init__(self, request):
        super().__init__(request.url)
        self.request = request


class InterceptAdapter(BaseAdapter):
    def send(self, request, **_):
        raise Intercepted(request)

    def close(self):
        pass


@pytest.fixture
def offline_client():
    client = ArangoClient(hosts="http://offline.invalid:8529")
    for session in client._sessions:
        session.mount("http://", InterceptAdapter())
    yield client
    client.close()


@pytest.fixture
def offline_db(offline_client):
    return offline_client.db("test")


def intercept(func, *args):
    """Return the request which the call would have sent."""
    with pytest.raises(Intercepted) as err:
        func(*args)
    return err.value.request


@pytest.mark.parametrize(
    "value, expected",
    [
        (RAW, ENC),
        ("%2e%2e", "%252e%252e"),
        ("a\\b c", "a%5Cb%20c"),
        ("naïve", "na%C3%AFve"),
        ("a_-:.@()+,=;$!*'", "a_-:.@()+,=;$!*'"),
        (123, "123"),
    ],
)
def test_encode_path_param(value, expected):
    assert encode_path_param(value) == expected


@pytest.mark.parametrize("value", ["", ".", ".."])
def test_encode_refuses_value(offline_db, value):
    with pytest.raises(PathParameterError):
        encode_path_param(value)
    with pytest.raises(DocumentParseError):
        offline_db.collection("users")._encode_id(f"users/{value}")


def test_encode_document_id(offline_db):
    """The collection name and the key are encoded separately."""
    assert offline_db.collection("users")._encode_id(f"users/{RAW}") == f"users/{ENC}"
    assert offline_db.collection(RAW)._encode_id(f"{RAW}/k1") == f"{ENC}/k1"


@pytest.mark.parametrize(
    "call, path",
    [
        # Collection and index
        (lambda db: db.collection(RAW).properties(), f"collection/{ENC}/properties"),
        (lambda db: db.delete_collection(RAW), f"collection/{ENC}"),
        (lambda db: db.collection("c").delete_index(RAW), f"index/c/{ENC}"),
        # Document
        (lambda db: db.collection("c").get(f"c/{RAW}"), f"document/c/{ENC}"),
        (lambda db: db.collection("c").update({"_key": RAW}), f"document/c/{ENC}"),
        # Graph
        (lambda db: db.graph(RAW).properties(), f"gharial/{ENC}"),
        (
            lambda db: db.graph("g").vertex_collection("c").get({"_id": f"c/{RAW}"}),
            f"gharial/g/vertex/c/{ENC}",
        ),
        (
            lambda db: db.graph("g").edge_collection("c").delete({"_key": RAW}),
            f"gharial/g/edge/c/{ENC}",
        ),
        # View and analyzer
        (lambda db: db.delete_view(RAW), f"view/{ENC}"),
        (lambda db: db.delete_analyzer(RAW), f"analyzer/{ENC}"),
        # Database, user and permission
        (lambda db: db.delete_database(RAW), f"database/{ENC}"),
        (lambda db: db.delete_user(RAW), f"user/{ENC}"),
        (
            lambda db: db.reset_permission(RAW, RAW, RAW),
            f"user/{ENC}/database/{ENC}/{ENC}",
        ),
        # Task, job, transaction and cursor
        (lambda db: db.delete_task(RAW), f"tasks/{ENC}"),
        (lambda db: AsyncJob(db.conn, RAW, None).cancel(), f"job/{ENC}/cancel"),
        (lambda db: db.fetch_transaction(RAW), f"transaction/{ENC}"),
        (
            lambda db: Cursor(
                db.conn, {"id": RAW, "hasMore": True, "result": []}
            ).close(),
            f"cursor/{ENC}",
        ),
        # AQL, Foxx and replication
        (lambda db: db.aql.delete_function(RAW), f"aqlfunction/{ENC}"),
        (lambda db: db.foxx.run_script("/m", RAW), f"foxx/scripts/{ENC}"),
        (
            lambda db: db.replication.delete_dump_batch(RAW),
            f"replication/batch/{ENC}",
        ),
    ],
)
def test_request_path(offline_db, call, path):
    request = intercept(call, offline_db)
    assert urlsplit(request.url).path == f"/_db/test/_api/{path}"


def test_database_name_in_path(offline_client):
    request = intercept(offline_client.db(RAW).collections)
    assert request.path_url == f"/_db/{ENC}/_api/collection"


def test_request_body_is_not_encoded(offline_db):
    doc = {"_key": RAW}
    request = intercept(offline_db.collection("users").insert, doc)
    assert json.loads(request.body) == doc

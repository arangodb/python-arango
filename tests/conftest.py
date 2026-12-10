import warnings
from dataclasses import dataclass

import pytest
from packaging import version

from arango import ArangoClient, formatter
from arango.database import StandardDatabase
from arango.http import DefaultHTTPClient
from arango.typings import Json
from tests.executors import TestAsyncApiExecutor, TestTransactionApiExecutor
from tests.helpers import (
    empty_collection,
    generate_col_name,
    generate_db_name,
    generate_graph_name,
    generate_jwt,
    generate_string,
    generate_username,
)


@dataclass
class GlobalData:
    url: str = None
    client: ArangoClient = None
    username: str = None
    password: str = None
    db_name: str = None
    sys_db: StandardDatabase = None
    tst_db: StandardDatabase = None
    bad_db: StandardDatabase = None
    geo_index: Json = None
    col_name: str = None
    icol_name: str = None
    graph_name: str = None
    ecol_name: str = None
    fvcol_name: str = None
    tvcol_name: str = None
    cluster: bool = None
    complete: bool = None
    replication: bool = None
    skip: list[str] = None
    foxx_path: str = None
    backup_path: str = None
    secret: str = None
    root_password: str = None
    db_version: version = version.parse("0.0.0")
    is_instrumented: bool = False
    crash: bool = False
    skip_arango_setup: bool = False


global_data = GlobalData()


def pytest_addoption(parser):
    parser.addoption(
        "--host", action="store", default="127.0.0.1", help="ArangoDB host address"
    )
    parser.addoption(
        "--port", action="append", default=None, help="ArangoDB coordinator ports"
    )
    parser.addoption(
        "--root", action="store", default="root", help="ArangoDB root user"
    )
    parser.addoption(
        "--password", action="store", default="passwd", help="ArangoDB password"
    )
    parser.addoption(
        "--secret",
        action="store",
        default="test-jwt-secret-0123456789abcdef",
        help="ArangoDB JWT secret",
    )
    parser.addoption(
        "--cluster", action="store_true", help="Run tests in a cluster setup"
    )
    parser.addoption(
        "--crash",
        action="store_true",
        help="Crashes the tests on API keyword (for debugging)",
    )
    parser.addoption(
        "--complete",
        action="store_true",
        help="Run extra async and transaction tests (not supported)",
    )
    parser.addoption("--replication", action="store_true", help="Run replication tests")
    parser.addoption(
        "--foxx-path",
        action="store",
        default="/tests/static/service.zip",
        help="Foxx tests service path",
    )
    parser.addoption(
        "--backup-path",
        action="store",
        default="local://tmp",
        help="Backup tests repository path",
    )
    parser.addoption(
        "--skip",
        action="store",
        nargs="*",
        choices=[
            "backup",  # backup tests
            "batch",  # batch API tests (deprecated)
            "jwt-secret-keyfile",  # server was not configured with a keyfile
            "foxx",  # foxx is not supported
            "js-transactions",  # javascript transactions are not supported
            "task",  # tasks API
            "enterprise",  # skip what used to be "enterprise-only" before 3.12
        ],
        default=[],
        help="Skip specific tests",
    )
    parser.addoption(
        "--skip-arango-setup",
        action="store_true",
        help="Skip the ArangoDB connection check during pytest configuration",
    )


def pytest_configure(config):
    if config.getoption("skip_arango_setup"):
        global_data.skip_arango_setup = True
        return

    ports = config.getoption("port")
    if ports is None:
        ports = ["8529"]
    hosts = [f"http://{config.getoption('host')}:{p}" for p in ports]  # noqa: E231
    url = hosts[0]
    secret = config.getoption("secret")
    cluster = config.getoption("cluster")
    root_password = config.getoption("password")
    root_user = config.getoption("root")

    host_resolver = "fallback"
    http_client = DefaultHTTPClient(request_timeout=120)

    client = ArangoClient(
        hosts=hosts, host_resolver=host_resolver, http_client=http_client
    )
    sys_db = client.db(
        name="_system",
        username=root_user,
        password=root_password,
        superuser_token=generate_jwt(secret),
        verify=True,
    )

    db_version = sys_db.version()
    global_data.is_instrumented = (
        "asan" in db_version or "tsan" in db_version or "coverage" in db_version
    )
    global_data.db_version = version.parse(db_version.split("-")[0])

    # Create a user and non-system database for testing.
    username = generate_username()
    password = generate_string()
    tst_db_name = generate_db_name()
    bad_db_name = generate_db_name()
    sys_db.create_database(
        name=tst_db_name,
        users=[
            {
                "active": True,
                "username": username,
                "password": password,
            }
        ],
    )
    tst_db = client.db(tst_db_name, username, password)
    bad_db = client.db(bad_db_name, username, password)

    # Create a standard collection for testing.
    col_name = generate_col_name()
    tst_col = tst_db.create_collection(col_name, edge=False)

    tst_col.add_index({"type": "persistent", "fields": ["val"]})
    if global_data.db_version < version.parse("4.0.0"):
        tst_col.add_index({"type": "fulltext", "fields": ["text"]})
    geo_index = tst_col.add_index({"type": "geo", "fields": ["loc"]})

    # Create a legacy edge collection for testing.
    icol_name = generate_col_name()
    tst_db.create_collection(icol_name, edge=True)

    # Create test vertex & edge collections and graph.
    graph_name = generate_graph_name()
    ecol_name = generate_col_name()
    fvcol_name = generate_col_name()
    tvcol_name = generate_col_name()
    tst_graph = tst_db.create_graph(graph_name)
    tst_graph.create_vertex_collection(fvcol_name)
    tst_graph.create_vertex_collection(tvcol_name)
    tst_graph.create_edge_definition(
        edge_collection=ecol_name,
        from_vertex_collections=[fvcol_name],
        to_vertex_collections=[tvcol_name],
    )

    # Update global config
    global_data.url = url
    global_data.client = client
    global_data.username = username
    global_data.password = password
    global_data.db_name = tst_db_name
    global_data.sys_db = sys_db
    global_data.tst_db = tst_db
    global_data.bad_db = bad_db
    global_data.geo_index = geo_index
    global_data.col_name = col_name
    global_data.icol_name = icol_name
    global_data.graph_name = graph_name
    global_data.ecol_name = ecol_name
    global_data.fvcol_name = fvcol_name
    global_data.tvcol_name = tvcol_name
    global_data.cluster = cluster
    global_data.complete = config.getoption("complete")
    global_data.replication = config.getoption("replication")
    global_data.secret = secret
    global_data.root_password = root_password
    global_data.skip = config.getoption("skip")
    global_data.backup_path = config.getoption("backup_path")
    global_data.foxx_path = config.getoption("foxx_path")
    global_data.crash = config.getoption("crash")


# noinspection PyShadowingNames
def pytest_unconfigure(*_):  # pragma: no cover
    sys_db = global_data.sys_db
    if sys_db is None:
        return

    # Remove all test async jobs.
    sys_db.clear_async_jobs()

    if global_data.db_version < version.parse("4.0.0"):
        # Remove all test tasks.
        for task in sys_db.tasks():
            task_name = task["name"]
            if task_name.startswith("test_task"):
                sys_db.delete_task(task_name, ignore_missing=True)

    # Remove all test users.
    for user in sys_db.users():
        username = user["username"]
        if username.startswith("test_user"):
            sys_db.delete_user(username, ignore_missing=True)

    # Remove all test databases.
    for db_name in sys_db.databases():
        if db_name.startswith("test_database"):
            sys_db.delete_database(db_name, ignore_missing=True)

    # Remove all test collections.
    for collection in sys_db.collections():
        col_name = collection["name"]
        if col_name.startswith("test_collection"):
            sys_db.delete_collection(col_name, ignore_missing=True)

    # # Remove all backups.
    if "backup" not in global_data.skip and "enterprise" not in global_data.skip:
        for backup_id in sys_db.backup.get()["list"].keys():
            sys_db.backup.delete(backup_id)

    global_data.client.close()


# noinspection PyProtectedMember
def pytest_generate_tests(metafunc):
    tst_db = global_data.tst_db
    bad_db = global_data.bad_db

    tst_dbs = [tst_db]
    bad_dbs = [bad_db]

    if global_data.complete:
        test = metafunc.module.__name__.split(".test_", 1)[-1]
        tst_conn = tst_db._conn
        bad_conn = bad_db._conn

        if test in {"aql", "collection", "document", "index"}:
            # Add test transaction databases
            tst_txn_db = StandardDatabase(tst_conn)
            tst_txn_db._executor = TestTransactionApiExecutor(tst_conn)
            tst_dbs.append(tst_txn_db)
            bad_txn_db = StandardDatabase(bad_conn)
            bad_txn_db._executor = TestTransactionApiExecutor(bad_conn)
            bad_dbs.append(bad_txn_db)

            # Add test async databases
            tst_async_db = StandardDatabase(tst_conn)
            tst_async_db._executor = TestAsyncApiExecutor(tst_conn)
            tst_dbs.append(tst_async_db)
            bad_async_db = StandardDatabase(bad_conn)
            bad_async_db._executor = TestAsyncApiExecutor(bad_conn)
            bad_dbs.append(bad_async_db)

    if "db" in metafunc.fixturenames and "bad_db" in metafunc.fixturenames:
        metafunc.parametrize("db,bad_db", zip(tst_dbs, bad_dbs))

    elif "db" in metafunc.fixturenames:
        metafunc.parametrize("db", tst_dbs)

    elif "bad_db" in metafunc.fixturenames:
        metafunc.parametrize("bad_db", bad_dbs)


@pytest.fixture(autouse=False)
def db_version():
    return global_data.db_version


@pytest.fixture(autouse=False)
def is_instrumented():
    return global_data.is_instrumented


@pytest.fixture(autouse=False)
def url():
    return global_data.url


@pytest.fixture(autouse=False)
def client():
    return global_data.client


@pytest.fixture(autouse=False)
def db_name():
    return global_data.db_name


@pytest.fixture(autouse=False)
def sys_db():
    return global_data.sys_db


@pytest.fixture(autouse=False)
def username():
    return global_data.username


@pytest.fixture(autouse=False)
def password():
    return global_data.password


@pytest.fixture(autouse=False)
def root_password():
    return global_data.root_password


@pytest.fixture(autouse=False)
def conn(db):
    return getattr(db, "_conn")


@pytest.fixture(autouse=False)
def col(db):
    collection = db.collection(global_data.col_name)
    empty_collection(collection)
    return collection


@pytest.fixture(autouse=False)
def bad_col(bad_db):
    return bad_db.collection(global_data.col_name)


@pytest.fixture(autouse=False)
def geo():
    return global_data.geo_index


@pytest.fixture(autouse=False)
def icol(db):
    collection = db.collection(global_data.icol_name)
    empty_collection(collection)
    return collection


@pytest.fixture(autouse=False)
def graph(db):
    return db.graph(global_data.graph_name)


@pytest.fixture(autouse=False)
def bad_graph(bad_db):
    return bad_db.graph(global_data.graph_name)


# noinspection PyShadowingNames
@pytest.fixture(autouse=False)
def fvcol(graph):
    collection = graph.vertex_collection(global_data.fvcol_name)
    empty_collection(collection)
    return collection


# noinspection PyShadowingNames
@pytest.fixture(autouse=False)
def tvcol(graph):
    collection = graph.vertex_collection(global_data.tvcol_name)
    empty_collection(collection)
    return collection


# noinspection PyShadowingNames
@pytest.fixture(autouse=False)
def bad_fvcol(bad_graph):
    return bad_graph.vertex_collection(global_data.fvcol_name)


# noinspection PyShadowingNames
@pytest.fixture(autouse=False)
def ecol(graph):
    collection = graph.edge_collection(global_data.ecol_name)
    empty_collection(collection)
    return collection


# noinspection PyShadowingNames
@pytest.fixture(autouse=False)
def bad_ecol(bad_graph):
    return bad_graph.edge_collection(global_data.ecol_name)


@pytest.fixture(autouse=False)
def docs():
    return [
        {"_key": "1", "val": 1, "text": "foo", "loc": [1, 1]},
        {"_key": "2", "val": 2, "text": "foo", "loc": [2, 2]},
        {"_key": "3", "val": 3, "text": "foo", "loc": [3, 3]},
        {"_key": "4", "val": 4, "text": "bar", "loc": [4, 4]},
        {"_key": "5", "val": 5, "text": "bar", "loc": [5, 5]},
        {"_key": "6", "val": 6, "text": "bar", "loc": [5, 5]},
    ]


@pytest.fixture(autouse=False)
def fvdocs():
    return [
        {"_key": "1", "val": 1},
        {"_key": "2", "val": 2},
        {"_key": "3", "val": 3},
    ]


@pytest.fixture(autouse=False)
def tvdocs():
    return [
        {"_key": "4", "val": 4},
        {"_key": "5", "val": 5},
        {"_key": "6", "val": 6},
    ]


@pytest.fixture(autouse=False)
def edocs():
    fv = global_data.fvcol_name
    tv = global_data.tvcol_name
    return [
        {"_key": "1", "_from": f"{fv}/1", "_to": f"{tv}/4"},
        {"_key": "2", "_from": f"{fv}/1", "_to": f"{tv}/5"},
        {"_key": "3", "_from": f"{fv}/6", "_to": f"{tv}/2"},
        {"_key": "4", "_from": f"{fv}/8", "_to": f"{tv}/7"},
    ]


@pytest.fixture(autouse=False)
def cluster():
    return global_data.cluster


@pytest.fixture(autouse=False)
def replication():
    return global_data.replication


@pytest.fixture(autouse=False)
def secret():
    return global_data.secret


@pytest.fixture
def backup_path():
    return global_data.backup_path


@pytest.fixture
def foxx_path():
    return global_data.foxx_path


@pytest.fixture
def skip_tests():
    return global_data.skip


@pytest.fixture
def crash_tests():
    return global_data.crash


@pytest.fixture(autouse=True)
def mock_formatters(monkeypatch, crash_tests):
    def mock_verify_format(body, result):
        body.pop("error", None)
        body.pop("code", None)
        result.pop("edge", None)

        # Remove all None values
        # Sometimes they are expected to be excluded from the body (see computedValues)
        result = {k: v for k, v in result.items() if v is not None}
        body = {k: v for k, v in body.items() if v is not None}

        if len(body) != len(result):
            before = sorted(body, key=lambda x: x.strip("_"))
            after = sorted(result, key=lambda x: x.strip("_"))
            if crash_tests:
                raise ValueError(f"\nIN: {before}\nOUT: {after}")
            else:
                warnings.warn(f"\nIN: {before}\nOUT: {after}")

        return result

    monkeypatch.setattr(formatter, "verify_format", mock_verify_format)

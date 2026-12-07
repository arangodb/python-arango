import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import jwt

from arango import ArangoClient
from arango.connection import BasicConnection, JwtConnection, JwtSuperuserConnection
from arango.errno import FORBIDDEN, HTTP_UNAUTHORIZED
from arango.exceptions import (
    AccessTokenCreateError,
    AccessTokenDeleteError,
    AccessTokenListError,
    JWTAuthError,
    JWTExpiredError,
    JWTSecretListError,
    JWTSecretReloadError,
    ServerConnectionError,
    ServerEncryptionError,
    ServerTLSError,
    ServerTLSReloadError,
    ServerVersionError,
)
from tests.helpers import (
    assert_raises,
    generate_jwt,
    generate_string,
    generate_token_name,
)


def test_auth_invalid_method(client, db_name, username, password):
    with assert_raises(ValueError) as err:
        client.db(
            name=db_name,
            username=username,
            password=password,
            verify=True,
            auth_method="bad_method",
        )
    assert "invalid auth_method" in str(err.value)


def test_auth_basic(client, db_name, username, password):
    db = client.db(
        name=db_name,
        username=username,
        password=password,
        verify=True,
        auth_method="basic",
    )
    assert isinstance(db.conn, BasicConnection)
    assert isinstance(db.version(), str)
    assert isinstance(db.properties(), dict)


def test_auth_jwt(client, db_name, username, password, secret):
    # Test JWT authentication with username and password.
    db = client.db(
        name=db_name,
        username=username,
        password=password,
        verify=True,
        auth_method="jwt",
    )
    assert isinstance(db.conn, JwtConnection)
    assert isinstance(db.version(), str)
    assert isinstance(db.properties(), dict)

    bad_password = generate_string()
    with assert_raises(JWTAuthError) as err:
        client.db(db_name, username, bad_password, auth_method="jwt")
    assert err.value.error_code == HTTP_UNAUTHORIZED

    # Test JWT authentication with user token.
    token = generate_jwt(secret)
    db = client.db("_system", user_token=token)
    assert isinstance(db.conn, JwtConnection)
    assert isinstance(db.version(), str)
    assert isinstance(db.properties(), dict)


def test_auth_jwt_concurrent_token_replacement(monkeypatch):
    # Verify overlapping token replacements cannot leave the stored token inconsistent.
    secret = "test-jwt-token-replacement-secret"
    first_token = generate_jwt(secret, exp=3600)
    second_token = generate_jwt(secret, exp=7200)
    reading_expiry = Event()
    resume = Event()
    original_decode = jwt.decode

    class PausedPayload(dict):
        def __getitem__(self, key):
            if key == "exp":
                reading_expiry.set()
                assert resume.wait(timeout=5), "Token replacement did not resume"
            return super().__getitem__(key)

    def decode(token, *args, **kwargs):
        payload = original_decode(token, *args, **kwargs)
        return PausedPayload(payload) if token == first_token else payload

    with closing(ArangoClient()) as client:
        connection = client.db(user_token=generate_jwt(secret, exp=10800)).conn
        monkeypatch.setattr("arango.connection.jwt.decode", decode)

        with ThreadPoolExecutor(max_workers=1) as executor:
            first_replacement = executor.submit(connection.set_token, first_token)
            try:
                # Pause the first replacement while the second one completes.
                assert reading_expiry.wait(timeout=5), "Expiry was not read"
                connection.set_token(second_token)
            finally:
                resume.set()
            first_replacement.result(timeout=5)

        payload = original_decode(
            connection._token, options={"verify_signature": False}
        )
        assert connection._token_exp == payload["exp"]


def test_auth_user_token_rejection(client, secret):
    # The token is unexpired, but the server will reject its signature.
    token = generate_jwt(secret + "-invalid")
    db = client.db("_system", user_token=token)

    with assert_raises(ServerVersionError) as err:
        db.version()
    assert err.value.http_code == HTTP_UNAUTHORIZED
    assert err.value.error_code == FORBIDDEN


# TODO re-examine commented out code
def test_auth_superuser_token(client, db_name, root_password, secret):
    token = generate_jwt(secret)
    db = client.db("_system", superuser_token=token)
    bad_db = client.db("_system", superuser_token="bad_token")

    assert isinstance(db.conn, JwtSuperuserConnection)
    assert isinstance(db.version(), str)
    assert isinstance(db.properties(), dict)

    # # Test get JWT secrets
    # secrets = db.jwt_secrets()
    # assert 'active' in secrets
    # assert 'passive' in secrets

    # Test get JWT secrets with bad database
    with assert_raises(JWTSecretListError) as err:
        bad_db.jwt_secrets()
    assert err.value.error_code == FORBIDDEN

    # # Test reload JWT secrets
    # secrets = db.reload_jwt_secrets()
    # assert 'active' in secrets
    # assert 'passive' in secrets

    # Test reload JWT secrets with bad database
    with assert_raises(JWTSecretReloadError) as err:
        bad_db.reload_jwt_secrets()
    assert err.value.error_code == FORBIDDEN

    # Test get TLS data
    result = db.tls()
    assert isinstance(result, dict)

    # Test get TLS data with bad database
    with assert_raises(ServerTLSError) as err:
        bad_db.tls()
    assert err.value.error_code == FORBIDDEN

    # Test reload TLS
    result = db.reload_tls()
    assert isinstance(result, dict)

    # Test reload TLS with bad database
    with assert_raises(ServerTLSReloadError) as err:
        bad_db.reload_tls()
    assert err.value.error_code == FORBIDDEN

    # # Test get encryption
    # result = db.encryption()
    # assert isinstance(result, dict)

    # Test reload user-defined encryption keys.
    with assert_raises(ServerEncryptionError) as err:
        bad_db.encryption()
    assert err.value.error_code == FORBIDDEN


def test_auth_jwt_expiry(client, db_name, root_password, secret):
    # Test automatic token refresh on expired token.
    db = client.db("_system", "root", root_password, auth_method="jwt")
    valid_token = generate_jwt(secret)
    expired_token = generate_jwt(secret, exp=-1000)
    db.conn._token = expired_token
    db.conn._auth_header = f"bearer {expired_token}"
    payload = jwt.decode(expired_token, options={"verify_signature": False})
    db.conn._token_exp = payload["exp"]
    assert isinstance(db.version(), str)

    # Test expiry error on db instantiation (superuser)
    with assert_raises(ServerConnectionError) as err:
        client.db("_system", superuser_token=expired_token, verify=True)

    # Test expiry error on db version (superuser)
    db = client.db("_system", superuser_token=expired_token)
    with assert_raises(ServerVersionError) as err:
        db.version()
    assert err.value.error_code == FORBIDDEN

    # Test expiry error on set_token (superuser).
    db = client.db("_system", superuser_token=valid_token)
    with assert_raises(JWTExpiredError) as err:
        db.conn.set_token(expired_token)

    # Test expiry error on db instantiation (user)
    with assert_raises(JWTExpiredError) as err:
        db = client.db("_system", user_token=expired_token)

    # Test expiry error on set_token (user).
    db = client.db("_system", user_token=valid_token)
    with assert_raises(JWTExpiredError) as err:
        db.conn.set_token(expired_token)


def test_auth_access_token(client, db_name, username, password, bad_db):
    # Login with basic auth
    db_auth_basic = client.db(
        name=db_name,
        username=username,
        password=password,
        verify=True,
        auth_method="basic",
    )

    # Create an access token
    token_name = generate_token_name()
    token = db_auth_basic.create_access_token(
        user=username, name=token_name, valid_until=int(time.time() + 3600)
    )
    assert token["active"] is True

    # Cannot create a token with the same name
    with assert_raises(AccessTokenCreateError):
        db_auth_basic.create_access_token(
            user=username, name=token_name, valid_until=int(time.time() + 3600)
        )

    # Authenticate with the created token
    access_token_db = client.db(
        name=db_name,
        username=username,
        password=token["token"],
        verify=True,
        auth_method="basic",
    )

    # List access tokens
    tokens = access_token_db.list_access_tokens(username)
    assert isinstance(tokens, list)
    with assert_raises(AccessTokenListError):
        bad_db.list_access_tokens(username)

    # Clean up
    access_token_db.delete_access_token(username, token["id"])
    with assert_raises(AccessTokenDeleteError):
        access_token_db.delete_access_token(username, token["id"])

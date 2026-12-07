"""Owner-controlled OAuth 2.1 authorization service for the isolated MCP Gateway.

OPT-IN ONLY: runs on loopback in a separate process; no nginx paths are changed
by importing this module. Never start it without a private owner password hash.
MCP SDK v1.29.0 supplies RFC 8414, DCR, PKCE token and revocation handlers.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import getpass
import hashlib
import hmac
import html
import json
import os
import secrets
import sqlite3
import stat
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

from mcp.server.auth.provider import (
    AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
    OAuthAuthorizationServerProvider, RefreshToken, TokenError, RegistrationError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import create_auth_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyHttpUrl, AnyUrl
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, PlainTextResponse
from starlette.routing import Route

from oauth_security import (
    digest_token, new_opaque_token, redirect_is_registered,
    resource_is_expected, token_matches, validate_redirect_uri,
    validate_s256_challenge,
)

SCOPE = "android:diagnostics"
PEER_SCOPE = "android:peer-transfer"
from public_config import require_origin
ISSUER = require_origin()
PUBLIC_MCP = ISSUER + "/mcp"
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS clients (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pending (
    digest TEXT PRIMARY KEY, client_id TEXT NOT NULL, payload TEXT NOT NULL,
    expires REAL NOT NULL, failures INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS codes (
    digest TEXT PRIMARY KEY, client_id TEXT NOT NULL, payload TEXT NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS access (
    digest TEXT PRIMARY KEY, client_id TEXT NOT NULL, payload TEXT NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS refresh (
    digest TEXT PRIMARY KEY, client_id TEXT NOT NULL, payload TEXT NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS owner_failures (attempted REAL NOT NULL);
CREATE INDEX IF NOT EXISTS owner_failures_attempted ON owner_failures(attempted);
"""


def owner_password_hash(password: str, salt: bytes | None = None) -> str:
    if len(password) < 20 or len(password) > 256:
        raise ValueError("owner password must be 20..256 characters")
    salt = salt or secrets.token_bytes(32)
    if len(salt) != 32:
        raise ValueError("invalid password salt")
    result = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=1, dklen=32, maxmem=128 * 1024 * 1024)
    return f"scrypt-v1:{salt.hex()}:{result.hex()}"


def check_owner_password(password: str, encoded: str) -> bool:
    try:
        scheme, salt_hex, secret_hex = encoded.split(":")
        if scheme != "scrypt-v1" or len(salt_hex) != 64 or len(secret_hex) != 64:
            return False
        return hmac.compare_digest(
            owner_password_hash(password, bytes.fromhex(salt_hex)).split(":")[2],
            secret_hex,
        )
    except (ValueError, TypeError):
        return False


class OAuthStore:
    """Small transactional SQLite store. Never stores raw access/refresh/code values."""

    def __init__(self, path: Path):
        if path.is_symlink():
            raise ValueError("OAuth database must not be a symlink")
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        if not path.is_file() or (os.name != "nt" and path.stat().st_mode & 0o077):
            raise ValueError("OAuth database must be private (0600)")
        self.path = path
        with self.connection() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            yield db
        finally:
            db.close()

    def put(self, table: str, token: str, client_id: str, payload: dict, expires: float):
        if table not in {"pending", "codes", "access", "refresh"}:
            raise ValueError("invalid OAuth table")
        with self.connection() as db:
            db.execute(
                f"INSERT INTO {table} (digest,client_id,payload,expires) VALUES (?,?,?,?)",
                (digest_token(token), client_id, json.dumps(payload), expires),
            )

    def get(self, table: str, token: str) -> tuple[str, dict] | None:
        if table not in {"pending", "codes", "access", "refresh"}:
            return None
        try:
            digest = digest_token(token)
        except (ValueError, TypeError):
            return None
        with self.connection() as db:
            row = db.execute(
                f"SELECT client_id,payload FROM {table} WHERE digest=? AND expires>?",
                (digest, time.time()),
            ).fetchone()
        return (row["client_id"], json.loads(row["payload"])) if row else None

    def consume(self, table: str, token: str, client_id: str) -> dict | None:
        if table not in {"pending", "codes", "refresh"}:
            return None
        try:
            digest = digest_token(token)
        except (ValueError, TypeError):
            return None
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                f"SELECT payload FROM {table} WHERE digest=? AND client_id=? AND expires>?",
                (digest, client_id, time.time()),
            ).fetchone()
            if row:
                db.execute(f"DELETE FROM {table} WHERE digest=?", (digest,))
            db.commit()
        return json.loads(row["payload"]) if row else None

    def revoke_grant(self, grant_id: str) -> None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for table in ("access", "refresh"):
                db.execute(
                    f"DELETE FROM {table} WHERE json_extract(payload, '$.grant_id')=?",
                    (grant_id,),
                )
            db.commit()

    def too_many_owner_failures(self) -> bool:
        with self.connection() as db:
            count = db.execute(
                "SELECT COUNT(*) FROM owner_failures WHERE attempted>?",
                (time.time() - 900,),
            ).fetchone()[0]
        return count >= 20

    def failed_login(self, ticket: str) -> None:
        digest = digest_token(ticket)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM owner_failures WHERE attempted<?", (time.time() - 900,))
            db.execute("INSERT INTO owner_failures (attempted) VALUES (?)", (time.time(),))
            db.execute("UPDATE pending SET failures=failures+1 WHERE digest=?", (digest,))
            db.execute("DELETE FROM pending WHERE digest=? AND failures>=5", (digest,))
            db.commit()

    def pending_attempts(self, ticket: str) -> int | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT failures FROM pending WHERE digest=? AND expires>?",
                (digest_token(ticket), time.time()),
            ).fetchone()
        return int(row[0]) if row else None


class OwnerOAuthProvider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    def __init__(self, store: OAuthStore, password_hash: str, issuer: str = ISSUER, resource: str = PUBLIC_MCP, *, enable_peer_scope: bool = False):
        self.store = store
        self.password_hash = password_hash
        self.issuer = issuer.rstrip("/")
        self.resource = resource
        # Opt-in only: normal production startup never issues this scope until
        # the scoped transfer resource handler and owner enrollment are ready.
        self.enabled_scopes = (SCOPE, PEER_SCOPE) if enable_peer_scope else (SCOPE,)

    def client_scope(self, client, requested=None):
        registered = (getattr(client, "scope", None) or SCOPE).split()
        selected = registered if not requested else list(requested)
        if len(registered) != 1 or registered[0] not in self.enabled_scopes or selected != registered:
            raise ValueError("OAuth scope must match the single registered client scope")
        return registered[0]

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        with self.store.connection() as db:
            row = db.execute("SELECT payload FROM clients WHERE id=?", (client_id,)).fetchone()
        return OAuthClientInformationFull.model_validate_json(row["payload"]) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not client_info.client_id or not client_info.redirect_uris or not (1 <= len(client_info.redirect_uris) <= 8):
            raise ValueError("invalid OAuth registration")
        try:
            self.client_scope(client_info)
        except ValueError:
            raise RegistrationError("invalid_client_metadata", "Select exactly one supported scope") from None
        for uri in client_info.redirect_uris:
            validate_redirect_uri(str(uri))
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            # Public DCR is intentionally bounded. Owner may remove an obsolete
            # registration offline; untrusted clients cannot fill the VPS disk.
            count = db.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
            if count >= 64:
                raise ValueError("OAuth client registration capacity reached")
            db.execute(
                "INSERT INTO clients (id,payload) VALUES (?,?)",
                (client_info.client_id, client_info.model_dump_json()),
            )
            db.commit()

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        validate_s256_challenge(params.code_challenge, "S256")
        selected_resource = params.resource or self.resource
        if not resource_is_expected(selected_resource, self.resource):
            raise AuthorizeError("invalid_request", "resource must identify the exact MCP endpoint")
        if not redirect_is_registered(str(params.redirect_uri), [str(u) for u in client.redirect_uris]):
            raise AuthorizeError("invalid_request", "redirect is not registered")
        try:
            scope = self.client_scope(client, params.scopes)
        except ValueError:
            raise AuthorizeError("invalid_scope", "scope must match registered client") from None
        ticket = new_opaque_token()
        self.store.put("pending", ticket, client.client_id, {
            "state": params.state, "scopes": [scope], "code_challenge": params.code_challenge,
            "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "resource": selected_resource,
        }, time.time() + 300)
        return f"{self.issuer}/owner/approve?request={quote(ticket)}"

    async def approve(self, ticket: str, password: str, consent: bool) -> str:
        attempts = self.store.pending_attempts(ticket)
        if attempts is None or attempts >= 5:
            raise HTTPException(400, "Authorization request expired")
        if self.store.too_many_owner_failures():
            raise HTTPException(429, "Too many owner login failures; retry later")
        if not check_owner_password(password, self.password_hash):
            self.store.failed_login(ticket)
            raise HTTPException(401, "Invalid owner credentials")
        pending = self.store.get("pending", ticket)
        if not pending:
            raise HTTPException(400, "Authorization request expired")
        client_id, params = pending
        client = await self.get_client(client_id)
        try:
            if client is None:
                raise ValueError("unknown client")
            selected_scope = self.client_scope(client, params["scopes"])
        except ValueError:
            raise HTTPException(400, "Authorization scope no longer available") from None
        if not consent:
            self.store.consume("pending", ticket, client_id)
            return construct_redirect_uri(params["redirect_uri"], error="access_denied", state=params["state"])
        consumed = self.store.consume("pending", ticket, client_id)
        if consumed is None:
            raise HTTPException(400, "Authorization request already used")
        code = new_opaque_token()
        authorization = AuthorizationCode(
            code=code, scopes=[selected_scope], expires_at=time.time() + 120,
            client_id=client_id, code_challenge=params["code_challenge"],
            redirect_uri=AnyUrl(params["redirect_uri"]),
            redirect_uri_provided_explicitly=params["redirect_uri_provided_explicitly"],
            resource=params["resource"], subject="owner",
        )
        payload = authorization.model_dump(mode="json")
        payload.pop("code", None)
        self.store.put("codes", code, client_id, payload, authorization.expires_at)
        return construct_redirect_uri(params["redirect_uri"], code=code, state=params["state"])

    async def load_authorization_code(self, client: OAuthClientInformationFull, code: str) -> AuthorizationCode | None:
        record = self.store.get("codes", code)
        if not record or record[0] != client.client_id:
            return None
        return AuthorizationCode.model_validate({**record[1], "code": code})

    async def exchange_authorization_code(self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode) -> OAuthToken:
        code = authorization_code.code
        existing = self.store.consume("codes", code, client.client_id)
        if not existing:
            raise TokenError("invalid_grant", "code already used or expired")
        try:
            scope = self.client_scope(client, existing["scopes"])
        except ValueError:
            raise TokenError("invalid_grant", "scope no longer available") from None
        if authorization_code.scopes != [scope]:
            raise TokenError("invalid_grant", "authorization scope mismatch")
        return self._issue(client.client_id, authorization_code.resource, [scope])

    def _issue(self, client_id: str, resource: str | None, scopes: list[str], grant_id: str | None = None) -> OAuthToken:
        if not resource_is_expected(resource, self.resource) or len(scopes) != 1 or scopes[0] not in self.enabled_scopes:
            raise TokenError("invalid_grant", "invalid resource or scope")
        access, refresh = new_opaque_token(), new_opaque_token()
        grant_id = grant_id or new_opaque_token()
        now = time.time()
        info = AccessToken(token=access, client_id=client_id, scopes=scopes,
                           expires_at=int(now + 900), resource=resource, subject="owner")
        access_data = info.model_dump(mode="json")
        access_data.pop("token", None)
        access_data["grant_id"] = grant_id
        self.store.put("access", access, client_id, access_data, now + 900)
        info2 = RefreshToken(token=refresh, client_id=client_id, scopes=scopes,
                             expires_at=int(now + 30 * 86400), subject="owner")
        refresh_data = info2.model_dump(mode="json")
        refresh_data.pop("token", None)
        self.store.put("refresh", refresh, client_id, {
            "refresh": refresh_data, "resource": resource, "grant_id": grant_id,
        }, now + 30 * 86400)
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=900,
                          refresh_token=refresh, scope=scopes[0])

    async def load_refresh_token(self, client: OAuthClientInformationFull, token: str) -> RefreshToken | None:
        record = self.store.get("refresh", token)
        if not record or record[0] != client.client_id:
            return None
        # Revocation must remain possible when a scope is switched off.
        # Exchange separately checks current scope and registered client.
        return RefreshToken.model_validate({**record[1]["refresh"], "token": token})

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        try:
            selected = self.client_scope(client, refresh_token.scopes)
        except ValueError:
            raise TokenError("invalid_grant", "scope no longer available") from None
        if scopes and scopes != [selected]:
            raise TokenError("invalid_scope", "scope escalation prohibited")
        record = self.store.consume("refresh", refresh_token.token, client.client_id)
        if not record:
            raise TokenError("invalid_grant", "refresh already used or expired")
        if record["refresh"]["scopes"] != [selected]:
            raise TokenError("invalid_grant", "refresh scope mismatch")
        return self._issue(client.client_id, record["resource"], [selected], grant_id=record["grant_id"])

    async def load_access_token(self, token: str) -> AccessToken | None:
        record = self.store.get("access", token)
        if not record:
            return None
        token_info = AccessToken.model_validate({**record[1], "token": token})
        # The resource verifier enforces enabled_scopes. Keep token loading
        # available to the revocation endpoint even after scope deactivation.
        if not resource_is_expected(token_info.resource, self.resource):
            return None
        return token_info

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        table = "access" if isinstance(token, AccessToken) else "refresh"
        record = self.store.get(table, token.token)
        if not record:
            return
        grant_id = record[1].get("grant_id")
        if grant_id:
            self.store.revoke_grant(grant_id)


def create_app(provider: OwnerOAuthProvider) -> Starlette:
    async def owner_page(request: Request):
        ticket = request.query_params.get("request", "")
        record = provider.store.get("pending", ticket)
        if not record:
            raise HTTPException(400, "Invalid or expired OAuth request")
        client = await provider.get_client(record[0])
        if not client:
            raise HTTPException(400, "Unregistered client")
        client_label = html.escape(getattr(client, "client_name", None) or record[0])
        try:
            selected_scope = provider.client_scope(client, record[1]["scopes"])
        except ValueError:
            raise HTTPException(400, "Authorization scope no longer available") from None
        scope_label = ("File transfer only / Только передача файлов; без общего управления Android."
                       if selected_scope == PEER_SCOPE else "Existing Android owner access / Действующий доступ владельца Android.")
        callback = urlsplit(validate_redirect_uri(record[1]["redirect_uri"]))
        callback_origin = f"{callback.scheme}://{callback.netloc}"
        return HTMLResponse(
            '<!doctype html><html><head><meta charset="utf-8"><title>BLAZAR OAuth</title></head>'
            '<body><h1>BLAZAR — подключение ИИ-клиента</h1>'
            f'<p>Клиент: <strong>{client_label}</strong></p>'
            '<p>Разрешение: доступ к инструментам BLAZAR от имени владельца.</p>'
            f'<p>OAuth scope: <strong>{html.escape(selected_scope)}</strong></p><p>{html.escape(scope_label)}</p>'
            f'<form method="post" action="/owner/approve">'
            f'<input type="hidden" name="request" value="{html.escape(ticket)}">'
            '<label>Пароль владельца <input type="password" name="password" required autocomplete="current-password"></label>'
            '<label><input type="checkbox" name="consent" value="yes" required> Я разрешаю подключение</label>'
            '<button type="submit">Разрешить</button></form></body></html>',
            headers={"Cache-Control": "no-store", "Content-Security-Policy": f"default-src 'none'; style-src 'unsafe-inline'; form-action 'self' {callback_origin}; base-uri 'none'; frame-ancestors 'none'", "X-Frame-Options": "DENY"},
        )

    async def owner_submit(request: Request):
        expected = provider.issuer
        origin = request.headers.get("origin")
        if origin != expected or request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
            raise HTTPException(403, "Invalid owner form origin")
        form = await request.form()
        if any(not isinstance(form.get(k), str) for k in ("request", "password")):
            raise HTTPException(400, "Invalid owner form")
        url = await provider.approve(form["request"], form["password"], form.get("consent") == "yes")
        return RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})

    routes = create_auth_routes(
        provider, AnyHttpUrl(provider.issuer),
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=list(provider.enabled_scopes), default_scopes=[SCOPE]),
        revocation_options=RevocationOptions(enabled=True),
    )
    routes.extend([
        Route("/owner/approve", owner_page, methods=["GET"]),
        Route("/owner/approve", owner_submit, methods=["POST"]),
    ])
    return Starlette(routes=routes)


def main() -> None:
    parser = argparse.ArgumentParser(description="BLAZAR owner OAuth authority (loopback only)")
    parser.add_argument("mode", choices=["serve", "hash-password"])
    parser.add_argument("--db", type=Path)
    parser.add_argument("--password-file", type=Path)
    parser.add_argument("--port", type=int, default=18767)
    parser.add_argument("--issuer", default=ISSUER)
    parser.add_argument("--resource", default=PUBLIC_MCP)
    args = parser.parse_args()
    if args.mode == "hash-password":
        password = getpass.getpass("New BLAZAR Android OAuth owner password (20+ chars): ")
        check = getpass.getpass("Repeat password: ")
        if password != check:
            parser.error("passwords differ")
        # Credential is never logged, printed, or stored in source.
        if not args.password_file:
            parser.error("hash-password requires --password-file")
        path = args.password_file
        if path.exists() or path.is_symlink():
            parser.error("password verifier exists; refuse overwrite")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                stream.write(owner_password_hash(password) + "\n")
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        print("OWNER_OAUTH_PASSWORD_VERIFIER_READY (contents withheld)")
        return
    if not args.db or not args.password_file:
        parser.error("serve requires --db and --password-file")
    if args.password_file.is_symlink() or not args.password_file.is_file():
        parser.error("owner password verifier must be an existing regular file")
    if os.name != "nt" and args.password_file.stat().st_mode & 0o077:
        parser.error("password verifier file must be owner-only (0600)")
    encoded = args.password_file.read_text(encoding="ascii").strip()
    if not encoded.startswith("scrypt-v1:"):
        parser.error("invalid password verifier")
    if args.issuer != ISSUER or args.resource != PUBLIC_MCP:
        parser.error("public issuer/resource must match reviewed owner Gateway")
    app = create_app(OwnerOAuthProvider(OAuthStore(args.db), encoded, args.issuer, args.resource))
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False,
                log_level="warning", proxy_headers=False)


if __name__ == "__main__":
    main()

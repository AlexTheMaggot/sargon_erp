from dataclasses import dataclass
import os
import re
import secrets
from urllib.parse import urlsplit


READ_SCOPE = 'mcp:read'
ADMIN_SCOPE = 'mcp:admin'
ACCESS_PREFIX = 'shenoll_oauth_'
METADATA_PATH = '/.well-known/oauth-protected-resource/mcp'


def generate_access_token(request):
    return ACCESS_PREFIX + secrets.token_urlsafe(48)


def generate_refresh_token(request):
    return 'shenoll_refresh_' + secrets.token_urlsafe(48)


def valid_url(value, *, origin=False):
    try:
        parsed = urlsplit(value)
        if (not parsed.hostname or parsed.username or parsed.password or parsed.fragment
                or parsed.query or not re.fullmatch(r'[A-Za-z0-9.-]+|::1', parsed.hostname)
                or (parsed.port is not None and not 1 <= parsed.port <= 65535)
                or any(ord(char) < 33 or ord(char) == 127 or char in '\\?#' for char in value)):
            return False
        if origin and parsed.path:
            return False
        return parsed.scheme == 'https' or (parsed.scheme == 'http' and parsed.hostname in {'localhost', '127.0.0.1', '::1'})
    except ValueError:
        return False


@dataclass(frozen=True)
class OAuthConfig:
    issuer: str
    client_id: str
    redirect_uri: str
    users: frozenset[int]
    admins: frozenset[int]

    @property
    def resource(self):
        return self.issuer + '/mcp'

    @property
    def scopes(self):
        return [READ_SCOPE, ADMIN_SCOPE] if self.admins else [READ_SCOPE]


def oauth_configuration():
    if os.environ.get('SHENOLL_MCP_HTTP_ENABLED') != '1' or os.environ.get('SHENOLL_MCP_OAUTH_ENABLED') != '1':
        return None
    issuer = os.environ.get('SHENOLL_MCP_OAUTH_ISSUER', '')
    client_id = os.environ.get('SHENOLL_MCP_OAUTH_CLIENT_ID', '')
    redirect_uri = os.environ.get('SHENOLL_MCP_OAUTH_REDIRECT_URI', '')
    try:
        users = frozenset(int(value) for value in os.environ.get('SHENOLL_MCP_OAUTH_USER_IDS', '').split())
        admins = frozenset(int(value) for value in os.environ.get('SHENOLL_MCP_OAUTH_ADMIN_USER_IDS', '').split())
    except ValueError:
        return None
    if (not valid_url(issuer, origin=True) or not valid_url(redirect_uri)
            or urlsplit(issuer).netloc not in os.environ.get('SHENOLL_MCP_HTTP_HOSTS', '').split()
            or (issuer.startswith('https://') and not redirect_uri.startswith('https://'))
            or not re.fullmatch(r'[A-Za-z0-9_-]{8,128}', client_id)
            or not users or any(not 1 <= user <= 2**63 - 1 for user in users) or not admins <= users):
        return None
    return OAuthConfig(issuer, client_id, redirect_uri, users, admins)


def profile_for_user(user, scopes, config):
    if (config is None or not user or not user.is_active or not user.is_superuser
            or user.pk not in config.users or not scopes or not set(scopes) <= set(config.scopes)):
        return None
    if ADMIN_SCOPE in scopes:
        return 'admin' if user.pk in config.admins else None
    return 'operational' if READ_SCOPE in scopes else None

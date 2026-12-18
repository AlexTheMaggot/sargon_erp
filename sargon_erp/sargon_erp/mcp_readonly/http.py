import asyncio
from hashlib import sha256
from hmac import compare_digest
from ipaddress import ip_address
import logging
import os
import re

from asgiref.sync import sync_to_async
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings

from .server import ToolError, connection_options, create_server
from .oauth_config import ACCESS_PREFIX, METADATA_PATH, READ_SCOPE, oauth_configuration


MAX_BODY = 32 * 1024
HOST_PATTERN = r'(?:[a-zA-Z0-9][a-zA-Z0-9.-]*|\[::1\])(?::[0-9]{1,5})?'
LOOPBACK_PATTERN = r'(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?'
CREDENTIALS = {
    'operational': 'SHENOLL_MCP_HTTP_OPERATIONAL_SHA256',
    'admin': 'SHENOLL_MCP_HTTP_ADMIN_SHA256',
}
TRANSPORT_HEADERS = {'host', 'origin', 'accept', 'content-type', 'content-length'}
logger = logging.getLogger(__name__)


def response(status, body=b'', headers=None):
    result = HttpResponse(body, status=status, headers=headers)
    result['Cache-Control'] = 'no-store'
    return result


def configuration():
    hosts = os.environ.get('SHENOLL_MCP_HTTP_HOSTS', '').split()
    origins = os.environ.get('SHENOLL_MCP_HTTP_ORIGINS', '').split()
    digests = {profile: os.environ.get(variable, '') for profile, variable in CREDENTIALS.items()}
    digests = {profile: digest for profile, digest in digests.items() if digest}
    if (not hosts or any(not re.fullmatch(HOST_PATTERN, host) for host in hosts)
            or any(origin.partition('://')[0] not in {'http', 'https'}
                   or origin.partition('://')[2] not in hosts for origin in origins)
            or (not digests and oauth_configuration() is None) or len(set(digests.values())) != len(digests)
            or any(not re.fullmatch(r'[0-9a-f]{64}', digest) for digest in digests.values())):
        return None
    return hosts, origins, digests


def authenticated_profile(authorization, digests):
    match = re.fullmatch(r'Bearer ([a-zA-Z0-9_-]{43,128})', authorization, flags=re.IGNORECASE | re.ASCII)
    if match is None:
        return None
    actual = sha256(match[1].encode('ascii')).hexdigest()
    return next((profile for profile, expected in digests.items() if compare_digest(actual, expected)), None)


def trusted_scheme(request, host):
    if request.is_secure():
        return True
    try:
        peer = ip_address(request.META.get('REMOTE_ADDR', ''))
    except ValueError:
        return False
    return peer.is_loopback and re.fullmatch(LOOPBACK_PATTERN, host) is not None


async def transport_response(request, body, profile, hosts, origins, oauth_scope=None):
    manager = StreamableHTTPSessionManager(
        create_server(profile, oauth_scope=oauth_scope), json_response=True, stateless=True, max_request_body_size=MAX_BODY,
        security_settings=TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins),
    )
    headers = [(name.lower().encode('ascii'), value.encode('latin-1')) for name, value in request.headers.items()
               if name.lower() in TRANSPORT_HEADERS or name.lower().startswith('mcp-')]
    scope = {'type': 'http', 'method': 'POST', 'scheme': request.scheme, 'path': '/mcp', 'headers': headers}
    request_sent = False
    result = None

    async def receive():
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {'type': 'http.request', 'body': body}
        await asyncio.Future()

    async def send(event):
        nonlocal result
        if event['type'] == 'http.response.start':
            result = response(event['status'], headers={name.decode('ascii'): value.decode('latin-1')
                                                         for name, value in event.get('headers', [])})
        elif event['type'] == 'http.response.body':
            result.write(event.get('body', b''))

    async with manager.run():
        await manager.handle_request(scope, receive, send)
    return result if result is not None else response(503)


@csrf_exempt
async def mcp_endpoint(request):
    config = configuration()
    if config is None or request.META.get('QUERY_STRING'):
        return response(404)
    hosts, origins, digests = config
    host, origin = request.headers.get('Host', ''), request.headers.get('Origin')
    if host not in hosts or (origin is not None and origin not in origins) or not trusted_scheme(request, host):
        return response(403)
    authorization = request.headers.get('Authorization', '')
    oauth_config = oauth_configuration()
    oauth_scope = None
    profile = None
    if oauth_config and authorization.lower().startswith('bearer ' + ACCESS_PREFIX):
        from .oauth import token_profile, valid_request
        from .oauth_config import ADMIN_SCOPE

        if valid_request(request, oauth_config):
            profile = await sync_to_async(token_profile)(authorization, oauth_config)
            oauth_scope = ADMIN_SCOPE if profile == 'admin' else READ_SCOPE
    elif not authorization.lower().startswith('bearer ' + ACCESS_PREFIX):
        profile = authenticated_profile(authorization, digests)
    if profile is None:
        challenge = 'Bearer'
        if oauth_config:
            challenge += f' resource_metadata="{oauth_config.issuer}{METADATA_PATH}", scope="{READ_SCOPE}"'
            if authorization:
                challenge += ', error="invalid_token"'
        return response(401, headers={'WWW-Authenticate': challenge})
    if request.method != 'POST':
        return response(405, headers={'Allow': 'POST'})
    try:
        connection_options(profile)
    except ToolError:
        return response(503)
    length = request.headers.get('Content-Length')
    if length and not re.fullmatch(r'[0-9]{1,10}', length):
        return response(400)
    if length and int(length) > MAX_BODY:
        return response(413)
    if (request.content_type or '').lower() != 'application/json':
        return response(415)
    try:
        body = await sync_to_async(request.read)(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            return response(413)
        return await transport_response(request, body, profile, hosts, origins, oauth_scope)
    except Exception:
        logger.error('MCP HTTP transport failed')
        return response(503)

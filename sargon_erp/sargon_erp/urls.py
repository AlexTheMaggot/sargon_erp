import os

from django.contrib import admin
from django.urls import include
from django.urls import path


urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include('api.urls')),
]

if os.environ.get('SHENOLL_MCP_HTTP_ENABLED') == '1':
    from .mcp_readonly.http import mcp_endpoint

    urlpatterns.append(path('mcp', mcp_endpoint, name='mcp'))

    if os.environ.get('SHENOLL_MCP_OAUTH_ENABLED') == '1':
        from .mcp_readonly import oauth

        urlpatterns.extend([
            path('.well-known/oauth-protected-resource', oauth.protected_resource_metadata),
            path('.well-known/oauth-protected-resource/mcp', oauth.protected_resource_metadata),
            path('.well-known/oauth-authorization-server', oauth.authorization_server_metadata),
            path('mcp/oauth/login', oauth.MCPLoginView.as_view()),
            path('mcp/oauth/authorize', oauth.MCPAuthorizationView.as_view()),
            path('mcp/oauth/token', oauth.token_endpoint),
            path('mcp/oauth/revoke', oauth.revoke_endpoint),
        ])

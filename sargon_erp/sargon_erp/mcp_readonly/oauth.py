from hashlib import sha256
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from oauth2_provider.models import get_access_token_model, get_application_model, get_grant_model
from oauth2_provider.oauth2_validators import OAuth2Validator
from oauth2_provider.views import AuthorizationView, RevokeTokenView, TokenView

from api.login_audit import record_login
from api.models import LoginAuditLog

from .oauth_config import ACCESS_PREFIX, ADMIN_SCOPE, READ_SCOPE, oauth_configuration, profile_for_user


AUTH_FIELDS = ('client_id', 'redirect_uri', 'response_type', 'scope', 'state', 'code_challenge',
               'code_challenge_method', 'resource')
AUTHORIZE_PATH = '/mcp/oauth/authorize'
SESSION_KEY = 'shenoll_mcp_oauth_consent'
MAX_FORM = 16 * 1024
AUTH_OPTIONAL_FIELDS = {'approval_prompt', 'prompt'}
TOKEN_FIELDS = {'grant_type', 'code', 'code_verifier', 'redirect_uri', 'resource', 'refresh_token', 'scope',
                'client_id', 'client_secret'}
REVOKE_FIELDS = {'token', 'token_type_hint', 'client_id', 'client_secret'}


def secure_response(result, *, callback_origin=None, browser_form=False):
    result['Cache-Control'] = 'no-store'
    result['Pragma'] = 'no-cache'
    result['Referrer-Policy'] = 'same-origin' if browser_form else 'no-referrer'
    result['X-Frame-Options'] = 'DENY'
    form_targets = "'self'" + (f' {callback_origin}' if callback_origin else '')
    result['Content-Security-Policy'] = f"default-src 'none'; style-src 'self'; form-action {form_targets}; frame-ancestors 'none'; base-uri 'none'"
    return result


def error_response(error, status=400):
    result = JsonResponse({'error': error}, status=status)
    if status == 401 and error == 'invalid_client':
        result['WWW-Authenticate'] = 'Basic realm="MCP OAuth"'
    return secure_response(result)


def valid_request(request, config):
    if config is None or settings.DEBUG or f'{request.scheme}://{request.get_host()}' != config.issuer:
        return False
    if config.issuer.startswith('http://'):
        from .http import trusted_scheme

        return trusted_scheme(request, request.get_host())
    return request.is_secure() and not settings.DEBUG and settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE


def application_allowed(application, config):
    return bool(config and application and application.client_id == config.client_id
                and application.client_type == 'confidential' and application.authorization_grant_type == 'authorization-code'
                and application.redirect_uris.split() == [config.redirect_uri] and not application.skip_authorization
                and application.hash_client_secret and application.registration_source == 'manual')


def get_application(config, *, lock=False):
    applications = get_application_model().objects
    if lock:
        applications = applications.select_for_update()
    application = applications.filter(client_id=config.client_id).first()
    return application if application_allowed(application, config) else None


def token_profile(authorization, config):
    match = re.fullmatch(r'Bearer (' + ACCESS_PREFIX + r'[A-Za-z0-9_-]{64})', authorization, flags=re.ASCII | re.IGNORECASE)
    if not config or not match:
        return None
    try:
        token = (get_access_token_model().objects.select_related('application', 'user')
                 .filter(token_checksum=sha256(match[1].encode('ascii')).hexdigest()).first())
        if token and token.is_valid() and token.resource == [config.resource] and application_allowed(token.application, config):
            return profile_for_user(token.user, token.scope.split(), config)
    except DatabaseError:
        return None
    return None


class MCPValidator(OAuth2Validator):
    def _load_application(self, client_id, request):
        config = oauth_configuration()
        if config is None or client_id != config.client_id:
            return None
        application = super()._load_application(client_id, request)
        return application if application_allowed(application, config) else None

    def validate_code(self, client_id, code, client, request, *args, **kwargs):
        config = oauth_configuration()
        if config is None or not super().validate_code(client_id, code, client, request, *args, **kwargs):
            return False
        grant = get_grant_model().objects.filter(code=code, application=client).first()
        return (grant is not None and grant.resource == [config.resource] and grant.code_challenge_method == 'S256'
                and profile_for_user(request.user, request.scopes, config) is not None)

    def validate_refresh_token(self, refresh_token, client, request, *args, **kwargs):
        if not super().validate_refresh_token(refresh_token, client, request, *args, **kwargs):
            return False
        config = oauth_configuration()
        original = request.refresh_token_instance
        return (config is not None and original.resource == [config.resource] and original.access_token is not None
                and profile_for_user(request.user, original.access_token.scope.split(), config) is not None)


def protected_resource_metadata(request):
    config = oauth_configuration()
    if not valid_request(request, config):
        return error_response('not_found', 404)
    if request.method != 'GET':
        return error_response('invalid_request', 405)
    return secure_response(JsonResponse({'resource': config.resource, 'authorization_servers': [config.issuer],
                                         'scopes_supported': config.scopes, 'bearer_methods_supported': ['header']}))


def authorization_server_metadata(request):
    config = oauth_configuration()
    if not valid_request(request, config):
        return error_response('not_found', 404)
    if request.method != 'GET':
        return error_response('invalid_request', 405)
    return secure_response(JsonResponse({
        'issuer': config.issuer, 'authorization_endpoint': config.issuer + AUTHORIZE_PATH,
        'token_endpoint': config.issuer + '/mcp/oauth/token', 'revocation_endpoint': config.issuer + '/mcp/oauth/revoke',
        'response_types_supported': ['code'], 'grant_types_supported': ['authorization_code', 'refresh_token'],
        'token_endpoint_auth_methods_supported': ['client_secret_basic', 'client_secret_post'],
        'revocation_endpoint_auth_methods_supported': ['client_secret_basic', 'client_secret_post'],
        'code_challenge_methods_supported': ['S256'], 'scopes_supported': config.scopes,
        'authorization_response_iss_parameter_supported': True,
    }))


def form_request(request):
    length = request.META.get('CONTENT_LENGTH', '')
    return (request.content_type == 'application/x-www-form-urlencoded' and length.isascii()
            and length.isdecimal() and len(length) <= 8 and int(length) <= MAX_FORM)


def client_credentials_valid(request, config):
    authorization = request.headers.get('Authorization')
    client_id, client_secret = request.POST.get('client_id'), request.POST.get('client_secret')
    if authorization:
        return (authorization.lower().startswith('basic ') and client_secret is None
                and client_id in (None, config.client_id))
    return client_id == config.client_id and bool(client_secret)


class MCPLoginForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if profile_for_user(user, [READ_SCOPE], oauth_configuration()) is None:
            raise self.get_invalid_login_error()


class MCPLoginView(LoginView):
    template_name = 'mcp_oauth/login.html'
    authentication_form = MCPLoginForm
    next_page = AUTHORIZE_PATH

    def form_valid(self, form):
        with transaction.atomic():
            response = super().form_valid(form)
            record_login(self.request, form.get_user(), LoginAuditLog.Method.MCP)
        return response

    def dispatch(self, request, *args, **kwargs):
        if not valid_request(request, oauth_configuration()):
            return error_response('not_found', 404)
        if request.method == 'POST' and (request.GET or not form_request(request)):
            return error_response('invalid_request')
        return secure_response(super().dispatch(request, *args, **kwargs), browser_form=True)

    def get_redirect_url(self):
        destination = super().get_redirect_url()
        return destination if destination.startswith(AUTHORIZE_PATH + '?') else ''


class MCPAuthorizationView(AuthorizationView):
    login_url = '/mcp/oauth/login'
    template_name = 'mcp_oauth/authorize.html'

    def dispatch(self, request, *args, **kwargs):
        config = oauth_configuration()
        if not valid_request(request, config):
            return error_response('not_found', 404)
        if request.method not in {'GET', 'POST'}:
            return error_response('invalid_request', 405)
        if request.method == 'POST' and (request.GET or not form_request(request)):
            return error_response('invalid_request')
        params = request.GET if request.method == 'GET' else request.POST
        allowed = set(AUTH_FIELDS) | AUTH_OPTIONAL_FIELDS
        if request.method == 'POST':
            allowed |= {'allow', 'csrfmiddlewaretoken', 'nonce', 'claims'}
        else:
            allowed.add('ui_locales')
        required = set(AUTH_FIELDS) - ({'scope'} if request.method == 'GET' else set())
        if (set(params) - allowed or not required <= set(params)
                or any(len(values) != 1 for _, values in params.lists())):
            return error_response('invalid_request')
        values = {field: params.get(field, READ_SCOPE) for field in AUTH_FIELDS}
        values['scope'] = ' '.join(sorted(values['scope'].split()))
        locales = params.get('ui_locales', '')
        if locales and (len(locales) > 128 or not re.fullmatch(r'[A-Za-z0-9-]+(?: [A-Za-z0-9-]+)*', locales)):
            return error_response('invalid_request')
        if (values['client_id'] != config.client_id or values['redirect_uri'] != config.redirect_uri
                or values['resource'] != config.resource or values['response_type'] != 'code'
                or values['code_challenge_method'] != 'S256' or not re.fullmatch(r'[A-Za-z0-9_-]{43}', values['code_challenge'])
                or not 1 <= len(values['state']) <= 512 or len(values['scope']) > 64 or not set(values['scope'].split()) <= set(config.scopes)
                or not values['scope'].split() or params.get('approval_prompt', 'force') != 'force'
                or params.get('prompt', '') not in ('', 'consent') or params.get('nonce') or params.get('claims')):
            return error_response('invalid_request')
        if not get_application(config):
            return error_response('invalid_client')
        if request.user.is_authenticated:
            if profile_for_user(request.user, values['scope'].split(), config) is None:
                return error_response('access_denied', 403)
            fingerprint = sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
            if request.method == 'GET':
                request.session[SESSION_KEY] = {'fingerprint': fingerprint, 'user': request.user.pk,
                                                'expires': timezone.now().timestamp() + 300}
            else:
                consent = request.session.pop(SESSION_KEY, {})
                if (consent.get('fingerprint') != fingerprint or consent.get('user') != request.user.pk
                        or consent.get('expires', 0) < timezone.now().timestamp()):
                    return error_response('invalid_request')
        callback = urlsplit(config.redirect_uri)
        return secure_response(super().dispatch(request, *args, **kwargs),
                               callback_origin=f'{callback.scheme}://{callback.netloc}', browser_form=True)

    def redirect(self, redirect_to, application):
        config = oauth_configuration()
        target, registered = urlsplit(redirect_to), urlsplit(config.redirect_uri)
        if target._replace(query='', fragment='') != registered or target.fragment:
            return error_response('invalid_request')
        parameters = [(key, value) for key, value in parse_qsl(target.query, keep_blank_values=True) if key != 'iss']
        parameters.append(('iss', config.issuer))
        return super().redirect(urlunsplit(target._replace(query=urlencode(parameters))), application)


@csrf_exempt
@sensitive_post_parameters('client_secret', 'code', 'code_verifier', 'refresh_token', 'token')
def token_endpoint(request):
    config = oauth_configuration()
    if not valid_request(request, config):
        return error_response('not_found', 404)
    if request.method != 'POST' or request.GET or not form_request(request):
        return error_response('invalid_request')
    if set(request.POST) - TOKEN_FIELDS or any(len(values) != 1 for _, values in request.POST.lists()):
        return error_response('invalid_request')
    if not client_credentials_valid(request, config):
        return error_response('invalid_client', 401)
    grant_type = request.POST.get('grant_type')
    if grant_type not in {'authorization_code', 'refresh_token'}:
        return error_response('unsupported_grant_type')
    resource = request.POST.get('resource')
    if resource != config.resource and not (grant_type == 'refresh_token' and resource is None):
        return error_response('invalid_target')
    if grant_type == 'authorization_code' and (request.POST.get('redirect_uri') != config.redirect_uri
            or 'scope' in request.POST or 'refresh_token' in request.POST
            or not re.fullmatch(r'[A-Za-z0-9._~-]{43,128}', request.POST.get('code_verifier', ''))):
        return error_response('invalid_request')
    if grant_type == 'refresh_token' and set(request.POST) & {'code', 'code_verifier', 'redirect_uri'}:
        return error_response('invalid_request')
    with transaction.atomic():
        if get_application(config, lock=True) is None:
            return error_response('invalid_client', 401)
        return secure_response(TokenView.as_view()(request))


@csrf_exempt
@sensitive_post_parameters('client_secret', 'token')
def revoke_endpoint(request):
    config = oauth_configuration()
    if not valid_request(request, config):
        return error_response('not_found', 404)
    if (request.method != 'POST' or request.GET or not form_request(request)
            or set(request.POST) - REVOKE_FIELDS or any(len(values) != 1 for _, values in request.POST.lists())):
        return error_response('invalid_request')
    if not client_credentials_valid(request, config):
        return error_response('invalid_client', 401)
    with transaction.atomic():
        if get_application(config, lock=True) is None:
            return error_response('invalid_client', 401)
        return secure_response(RevokeTokenView.as_view()(request))

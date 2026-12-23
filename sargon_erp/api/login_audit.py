from ipaddress import ip_address

from django.conf import settings

from .models import LoginAuditLog, UserProfile


def _parse_ip(value):
    try:
        parsed = ip_address(value)
        if parsed.version == 6:
            if parsed.scope_id is not None:
                return None
            return parsed.ipv4_mapped or parsed
        return parsed
    except (TypeError, ValueError):
        return None


def client_ip(request):
    peer = _parse_ip(request.META.get('REMOTE_ADDR'))
    if peer and peer.is_loopback and getattr(settings, 'LOGIN_AUDIT_TRUST_PROXY_IP', False):
        forwarded = _parse_ip(request.headers.get('X-Real-IP'))
        if forwarded:
            return str(forwarded)
    return str(peer) if peer else None


def client_platform(user_agent):
    agent = user_agent[:2048].lower()
    browsers = (
        ('Edge', ('edg/', 'edga/', 'edgios/', 'edge/')),
        ('Opera', ('opr/', 'opera/', 'opios/')),
        ('Samsung Internet', ('samsungbrowser/',)),
        ('Yandex Browser', ('yabrowser/',)),
        ('Firefox', ('firefox/', 'fxios/')),
        ('Chrome', ('chrome/', 'crios/')),
        ('Chromium', ('chromium/',)),
        ('Safari', ('safari/',)),
    )
    systems = (
        ('iOS', ('iphone', 'ipod')),
        ('Android', ('android',)),
        ('Windows', ('windows',)),
        ('ChromeOS', ('cros',)),
        ('macOS', ('macintosh', 'mac os x')),
        ('Linux', ('linux',)),
    )
    browser = next((name for name, markers in browsers if any(marker in agent for marker in markers)), '')
    operating_system = ('iPadOS' if 'ipad' in agent or ('macintosh' in agent and 'mobile/' in agent)
                        else next((name for name, markers in systems if any(marker in agent for marker in markers)), ''))
    return browser, operating_system


def record_login(request, user, method):
    profile = UserProfile.objects.select_related('group').filter(user_id=user.pk).first()
    group = profile.group if profile else None
    browser, operating_system = client_platform(request.headers.get('User-Agent', ''))
    return LoginAuditLog.objects.create(
        user_id=user.pk,
        username=user.get_username(),
        full_name=' '.join(part.strip() for part in (user.last_name, user.first_name) if part.strip()),
        group_id=group.pk if group else None,
        group_name=group.name if group else '',
        ip_address=client_ip(request),
        browser=browser,
        operating_system=operating_system,
        method=method,
    )

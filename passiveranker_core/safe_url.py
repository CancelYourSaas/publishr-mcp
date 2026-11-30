"""
SSRF guard for user-supplied URLs that the server fetches on the caller's behalf
(webhooks, WordPress/Ghost/CMS site URLs, sitemap fetches, etc).
"""

import ipaddress
import os
import socket
from urllib.parse import urljoin, urlparse

import requests

REDIRECT_STATUS_CODES = (301, 302, 303, 307, 308)


_CGNAT_RANGE = ipaddress.ip_network('100.64.0.0/10')


def _is_blocked_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return (
        addr.is_loopback
        or addr.is_private  # covers RFC1918 + link-local + friends for both v4/v6
        or addr.is_link_local  # explicit: includes 169.254.169.254 cloud metadata
        or addr.is_unspecified
        or addr.is_multicast
        or addr.is_reserved
        or addr in _CGNAT_RANGE  # 100.64.0.0/10 carrier-grade NAT
    )


def assert_public_http_url(url: str) -> str:
    """Raise ValueError unless `url` is a public http(s) URL.

    Resolves the hostname and rejects it if ANY resolved address is loopback,
    private (RFC1918), link-local (incl. 169.254.169.254 cloud metadata),
    unspecified, multicast, reserved, or carrier-grade NAT (100.64.0.0/10)
    (IPv4 or IPv6). Returns the url unchanged when it passes.

    Note: this only checks the address at call time (TOCTOU) - a DNS record
    could be changed to point at a private address after this check and
    before the actual request (DNS rebinding). That gap is accepted here.

    Set ALLOW_PRIVATE_WEBHOOK_URLS=1 to bypass this check for local dev/e2e.
    """
    if os.getenv('ALLOW_PRIVATE_WEBHOOK_URLS', '').strip() == '1':
        return url

    raw = str(url or '').strip()
    if not raw:
        raise ValueError('URL is required')

    parsed = urlparse(raw)
    if parsed.scheme not in ('http', 'https'):
        raise ValueError('URL must use http or https')

    hostname = parsed.hostname
    if not hostname:
        raise ValueError('URL must include a hostname')
    if hostname.lower() == 'localhost':
        raise ValueError('URL host is not allowed')

    try:
        addrinfo = socket.getaddrinfo(hostname, None)
    except (socket.gaierror, UnicodeError) as exc:
        raise ValueError(f'Could not resolve host: {hostname}') from exc

    for _family, _type, _proto, _canonname, sockaddr in addrinfo:
        ip = sockaddr[0]
        if _is_blocked_ip(ip):
            raise ValueError('URL host resolves to a disallowed address')

    return raw


_CROSS_ORIGIN_SAFE_HEADERS = {'user-agent', 'accept', 'accept-language', 'accept-encoding', 'content-type'}


def _origin(url: str):
    parsed = urlparse(url)
    return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80)


def safe_request(method: str, url: str, *, max_redirects: int = 3, **kwargs):
    """requests.request() wrapper that re-validates every redirect hop.

    assert_public_http_url() alone only checks the URL it is given - a public
    host can still respond with a redirect (301/302/303/307/308) pointing at
    a private/internal address, and a normal requests call would silently
    follow it. This validates `url`, sends the request with redirects
    disabled, and on a redirect response re-validates the resolved Location
    (resolved against the current URL) before following it, up to
    `max_redirects` hops. Raises ValueError if any hop fails validation or
    the hop limit is exceeded. Returns the final response.

    Also matches requests' own redirect semantics and avoids leaking
    credentials across hosts: a 303 (or a 301/302 following a POST) switches
    to GET and drops the body (json/data/files); a redirect to a different
    origin (scheme, host or port) drops `auth`, cookies and every header
    outside a small allowlist, so API-key headers never leave their origin.
    """
    current = assert_public_http_url(url)
    current_method = method.upper()
    kwargs = dict(kwargs)
    kwargs['allow_redirects'] = False

    hops = 0
    while True:
        response = requests.request(current_method, current, **kwargs)
        if response.status_code not in REDIRECT_STATUS_CODES:
            return response
        if hops >= max_redirects:
            raise ValueError('Too many redirects')
        location = response.headers.get('Location')
        if not location:
            return response

        next_url = assert_public_http_url(urljoin(current, location))

        if response.status_code == 303 or (
            response.status_code in (301, 302) and current_method == 'POST'
        ):
            current_method = 'GET'
            for key in ('json', 'data', 'files'):
                kwargs.pop(key, None)

        if _origin(next_url) != _origin(current):
            kwargs.pop('auth', None)
            kwargs.pop('cookies', None)
            headers = kwargs.get('headers')
            if headers:
                # Allowlist, not denylist: custom key headers (X-PassiveRanker-Key,
                # X-Api-Key, ...) must never follow a redirect to another origin.
                kwargs['headers'] = {
                    k: v for k, v in headers.items() if k.lower() in _CROSS_ORIGIN_SAFE_HEADERS
                }

        current = next_url
        hops += 1

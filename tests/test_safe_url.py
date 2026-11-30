"""Tests for the SSRF guard in utils/safe_url.py.

socket.getaddrinfo is monkeypatched so these are deterministic and offline.
"""

from __future__ import annotations

import socket
import unittest
from unittest.mock import patch

from passiveranker_core.safe_url import assert_public_http_url, safe_request


def _addrinfo(*ips):
    """Build a fake socket.getaddrinfo() result for the given IP strings."""
    return [
        (socket.AF_INET6 if ':' in ip else socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 0))
        for ip in ips
    ]


class _FakeResponse:
    def __init__(self, status_code, location=None):
        self.status_code = status_code
        self.headers = {'Location': location} if location else {}


class SafeUrlTests(unittest.TestCase):
    def test_public_host_is_allowed(self):
        with patch('socket.getaddrinfo', return_value=_addrinfo('93.184.216.34')):
            self.assertEqual(
                assert_public_http_url('https://example.com/webhook'),
                'https://example.com/webhook',
            )

    def test_literal_localhost_rejected(self):
        with self.assertRaises(ValueError):
            assert_public_http_url('http://localhost/webhook')

    def test_loopback_ip_rejected(self):
        with patch('socket.getaddrinfo', return_value=_addrinfo('127.0.0.1')):
            with self.assertRaises(ValueError):
                assert_public_http_url('http://127.0.0.1/webhook')

    def test_private_rfc1918_rejected(self):
        with patch('socket.getaddrinfo', return_value=_addrinfo('10.0.0.5')):
            with self.assertRaises(ValueError):
                assert_public_http_url('http://internal.example.com/webhook')

    def test_link_local_metadata_ip_rejected(self):
        with patch('socket.getaddrinfo', return_value=_addrinfo('169.254.169.254')):
            with self.assertRaises(ValueError):
                assert_public_http_url('http://metadata.example.com/latest/meta-data')

    def test_ipv6_loopback_rejected(self):
        with patch('socket.getaddrinfo', return_value=_addrinfo('::1')):
            with self.assertRaises(ValueError):
                assert_public_http_url('http://v6.example.com/webhook')

    def test_non_http_scheme_rejected(self):
        with self.assertRaises(ValueError):
            assert_public_http_url('ftp://example.com/webhook')

    def test_missing_url_rejected(self):
        with self.assertRaises(ValueError):
            assert_public_http_url('')

    def test_unresolvable_host_rejected(self):
        with patch('socket.getaddrinfo', side_effect=socket.gaierror('no such host')):
            with self.assertRaises(ValueError):
                assert_public_http_url('http://does-not-resolve.invalid/webhook')

    def test_escape_hatch_allows_private_url(self):
        with patch.dict('os.environ', {'ALLOW_PRIVATE_WEBHOOK_URLS': '1'}):
            with patch('socket.getaddrinfo', return_value=_addrinfo('127.0.0.1')):
                self.assertEqual(
                    assert_public_http_url('http://127.0.0.1/webhook'),
                    'http://127.0.0.1/webhook',
                )


class SafeRequestTests(unittest.TestCase):
    def _dns(self, host):
        return {
            'public.example.com': _addrinfo('93.184.216.34'),
            'also-public.example.com': _addrinfo('93.184.216.35'),
            'internal.example.com': _addrinfo('10.0.0.5'),
        }[host]

    def test_redirect_to_private_ip_is_rejected(self):
        with patch('socket.getaddrinfo', side_effect=lambda host, *a, **k: self._dns(host)), \
             patch('requests.request', return_value=_FakeResponse(302, 'http://internal.example.com/secret')) as mock_request:
            with self.assertRaises(ValueError):
                safe_request('GET', 'http://public.example.com/start', timeout=5)
            # Only the first (blocked-on-redirect) request should have gone out.
            self.assertEqual(mock_request.call_count, 1)

    def test_redirect_public_to_public_is_followed(self):
        responses = [
            _FakeResponse(302, 'http://also-public.example.com/final'),
            _FakeResponse(200),
        ]
        with patch('socket.getaddrinfo', side_effect=lambda host, *a, **k: self._dns(host)), \
             patch('requests.request', side_effect=responses) as mock_request:
            response = safe_request('GET', 'http://public.example.com/start', timeout=5)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_request.call_count, 2)
        first_call_url = mock_request.call_args_list[0].args[1]
        second_call_url = mock_request.call_args_list[1].args[1]
        self.assertEqual(first_call_url, 'http://public.example.com/start')
        self.assertEqual(second_call_url, 'http://also-public.example.com/final')
        # Redirects must be disabled on the underlying call - safe_request handles them itself.
        self.assertFalse(mock_request.call_args_list[0].kwargs['allow_redirects'])

    def test_cross_host_redirect_drops_auth_and_switches_to_get(self):
        responses = [
            _FakeResponse(302, 'http://also-public.example.com/final'),
            _FakeResponse(200),
        ]
        with patch('socket.getaddrinfo', side_effect=lambda host, *a, **k: self._dns(host)), \
             patch('requests.request', side_effect=responses) as mock_request:
            response = safe_request(
                'POST',
                'http://public.example.com/start',
                json={'a': 1},
                headers={'Authorization': 'Bearer secret'},
                auth=('user', 'pass'),
                cookies={'session': 'abc'},
                timeout=5,
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_request.call_count, 2)

        first_method = mock_request.call_args_list[0].args[0]
        second_method = mock_request.call_args_list[1].args[0]
        self.assertEqual(first_method, 'POST')
        self.assertEqual(second_method, 'GET')

        second_kwargs = mock_request.call_args_list[1].kwargs
        self.assertNotIn('Authorization', second_kwargs.get('headers') or {})
        self.assertNotIn('auth', second_kwargs)
        self.assertNotIn('cookies', second_kwargs)
        self.assertNotIn('json', second_kwargs)


    def test_cross_host_redirect_drops_custom_key_headers(self):
        responses = [_FakeResponse(302, 'http://also-public.example.com/final'), _FakeResponse(200)]
        with patch('socket.getaddrinfo', side_effect=lambda host, *a, **k: self._dns(host)), \
             patch('requests.request', side_effect=responses) as mock_request:
            safe_request('GET', 'http://public.example.com/start', timeout=5,
                         headers={'X-PassiveRanker-Key': 'k', 'User-Agent': 'ua'})
        self.assertEqual(mock_request.call_args_list[1].kwargs['headers'], {'User-Agent': 'ua'})

    def test_https_to_http_downgrade_on_same_host_drops_auth(self):
        responses = [_FakeResponse(302, 'http://public.example.com/final'), _FakeResponse(200)]
        with patch('socket.getaddrinfo', side_effect=lambda host, *a, **k: self._dns(host)), \
             patch('requests.request', side_effect=responses) as mock_request:
            safe_request('GET', 'https://public.example.com/start', timeout=5,
                         auth=('user', 'pass'), headers={'Authorization': 'Bearer secret'})
        second = mock_request.call_args_list[1].kwargs
        self.assertNotIn('auth', second)
        self.assertNotIn('Authorization', second.get('headers') or {})

    def test_same_origin_redirect_keeps_auth(self):
        responses = [_FakeResponse(302, '/final'), _FakeResponse(200)]
        with patch('socket.getaddrinfo', side_effect=lambda host, *a, **k: self._dns(host)), \
             patch('requests.request', side_effect=responses) as mock_request:
            safe_request('GET', 'https://public.example.com/start', timeout=5,
                         headers={'X-PassiveRanker-Key': 'k'})
        self.assertEqual(mock_request.call_args_list[1].kwargs['headers'], {'X-PassiveRanker-Key': 'k'})

if __name__ == '__main__':
    unittest.main()

"""HTTP smoke test against a real gunicorn server (cookies, CSRF, redirects).

Run with the platform runner:
    manus-webdev-test run --empty-db \
        --server "gunicorn --workers 1 --threads 8 --timeout 0 --bind 127.0.0.1:{{PORT}} wsgi:app" \
        --health /health -- python -m unittest tests.test_http_smoke -v
Skipped when MANUS_WEBDEV_TEST_BASE_URL is not set.
"""
import http.cookiejar
import os
import re
import unittest
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get('MANUS_WEBDEV_TEST_BASE_URL', '').rstrip('/')


class Browser:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.url = None

    def open(self, path, data=None, follow=True):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(self.url + path, data=body, method='POST' if data is not None else 'GET')
        if data is not None:
            req.add_header('Content-Type', 'application/x-www-form-urlencoded')
        try:
            with self.op.open(req, timeout=60) as r:
                return r.status, r.geturl(), r.read().decode('utf-8'), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.geturl(), e.read().decode('utf-8', 'replace'), e.headers


def csrf(html):
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


@unittest.skipUnless(BASE, 'needs MANUS_WEBDEV_TEST_BASE_URL (--server)')
class HttpSmoke(unittest.TestCase):
    def test_full_flow_over_http(self):
        b = Browser()
        b.url = BASE
        code, url, html, _ = b.open('/health')
        self.assertEqual(code, 200)
        self.assertIn('"ok"', html)
        name = 'smoke' + os.urandom(4).hex()
        code, url, html, _ = b.open('/auth')
        self.assertEqual(code, 200)
        self.assertIn('WordBank', html)
        code, url, html, _ = b.open('/auth', {'csrf': csrf(html), 'mode': 'register', 'name': name,
                                              'password': 'password123', 'minutes': '30'})
        self.assertEqual(code, 200)
        self.assertTrue(url.endswith('/diagnosis'), url)
        steps = 0
        while '초기 진단 결과' not in html:
            steps += 1
            self.assertLess(steps, 40)
            mid = re.search(r'name="mid" value="(\d+)"', html).group(1)
            vals = re.findall(r'data-ans="(-?\d+)"', html)
            code, url, html, _ = b.open('/diagnosis', {'csrf': csrf(html), 'mid': mid, 'ans': vals[0] if vals else '-1'})
            self.assertEqual(code, 200)
        code, url, html, _ = b.open('/')
        self.assertEqual(code, 200)
        self.assertTrue(url.endswith(BASE + '/'), url)
        self.assertIn('오늘의 학습', html)
        for _ in range(2):
            code, url, html, _ = b.open('/learn')
            m = re.search(r'action="/bundle/(\d+)/start"', html)
            if m:
                code, url, html, _ = b.open(f'/bundle/{m.group(1)}/start', {'csrf': csrf(html)})
                self.assertEqual(code, 200)
                self.assertIn('/learn', url)
            mid = re.search(r'action="/learn/(\d+)"', html).group(1)
            code, url, html, _ = b.open(f'/learn/{mid}', {'csrf': csrf(html), 'grade': '3', 'seconds': '4.5'})
            self.assertEqual(code, 200)
        code, url, html, _ = b.open('/')
        self.assertIn('2 /', html)
        code, url, html, _ = b.open('/export/research.csv')
        self.assertEqual(code, 200)
        self.assertEqual(len([l for l in html.splitlines() if l]), 3)
        # logout and login again
        code, url, html, _ = b.open('/')
        code, url, html, _ = b.open('/logout', {'csrf': csrf(html)})
        self.assertEqual(code, 200)
        self.assertTrue(url.endswith('/auth'))
        code, url, html, _ = b.open('/auth', {'csrf': csrf(html), 'mode': 'login', 'name': name, 'password': 'password123'})
        self.assertEqual(code, 200)
        self.assertTrue(url.endswith(BASE + '/'), url)
        code, url, html, _ = b.open('/')
        self.assertIn('2 /', html)


if __name__ == '__main__':
    unittest.main()

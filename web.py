"""The only place that talks to the internet: HTTPS GET/POST to a fixed list of hosts, through curl.

curl is kept (rather than urllib) because it is what the fishing site is known to accept. The restrictions matter because
some addresses come from the pages themselves: an unchecked one could be read by curl as an option or as a local file.
"""
import json
import subprocess
from urllib.parse import urlsplit

ALLOWED_HOSTS = {
    "habbofishing.com", "www.habbofishing.com", "br.habbofishing.com",
    "origins.habbo.com", "origins.habbo.com.br", "origins.habbo.es",
}
MAX_BYTES = 10_000_000


class WebError(Exception):
    pass


def check_url(url):
    try:
        u = urlsplit(url)
        ok = u.scheme == "https" and u.hostname in ALLOWED_HOSTS and u.port in (None, 443) and not u.username
    except ValueError:
        ok = False
    if not ok or any(c.isspace() or not c.isprintable() for c in url):
        raise WebError(f"address not allowed: {url!r}")
    return url


def _curl(url, jar, post, headers):
    # -q must come first: it ignores ~/.curlrc
    args = ["curl", "-q", "--silent", "--show-error", "--fail", "--proto", "=https", "--globoff", "--max-time", "20",
            "--max-filesize", str(MAX_BYTES)]
    if jar:
        args += ["--cookie", jar, "--cookie-jar", jar]
    for h in headers:
        if "\n" in h or "\r" in h:
            raise WebError("invalid header")
        args += ["--header", h]
    if post is not None:
        args += ["--data-binary", "@-"]
    args += ["--write-out", "\n%{http_code} %{redirect_url}", "--url", check_url(url)]
    try:
        r = subprocess.run(args, input=(post or "").encode(), capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise WebError(f"could not run curl: {e}") from None
    body, _, status = r.stdout.decode("utf-8", "replace").rpartition("\n")
    code, _, redirect = status.partition(" ")
    if r.returncode:
        raise WebError(f"{urlsplit(url).hostname}: {r.stderr.decode(errors='replace').strip()}")
    return code, redirect, body


def fetch(url, jar=None, post=None, headers=()):
    """Text of the page. Each redirect is checked against the allowed hosts before it is followed."""
    for _ in range(5):
        code, redirect, body = _curl(url, jar, post, headers)
        if code == "200":
            return body
        if not redirect or post is not None:
            raise WebError(f"{urlsplit(url).hostname}: HTTP {code}")
        url = redirect
    raise WebError("too many redirects")


def fetch_json(url):
    try:
        return json.loads(fetch(url))
    except ValueError:
        raise WebError(f"{urlsplit(url).hostname}: the answer is not JSON") from None


def livewire(page_url, body, jar):
    """Repeat the call the fishing site's own page makes to load its lists (Livewire)."""
    root = "https://" + urlsplit(check_url(page_url)).hostname
    return json.loads(fetch(root + "/livewire/update", jar=jar, post=json.dumps(body),
                            headers=("Content-Type: application/json", "X-Livewire: 1", f"Referer: {page_url}")))

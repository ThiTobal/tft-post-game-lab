"""Riot API request wrapper.

Run logs are public, so nothing here logs a URL or a response body: they carry Riot IDs and PUUIDs."""
import logging
import time

import requests

PLATFORM_TO_CLUSTER = {
    "na1": "americas", "br1": "americas", "la1": "americas", "la2": "americas", "pbe1": "americas",
    "euw1": "europe", "eun1": "europe", "tr1": "europe", "ru": "europe",
    "kr": "asia", "jp1": "asia",
    "oc1": "sea", "sg2": "sea", "tw2": "sea", "vn2": "sea",
}

MAX_RETRIES = 5
# Stay under the key's limits (20/s and 100/2min for dev/personal keys).
LIMITS = [(19, 1.0), (95, 120.0)]


class RateLimiter:
    """Sliding-window limiter: before each request, wait until every (count, seconds) window has room."""

    def __init__(self, limits, now=time.monotonic, sleep=time.sleep):
        self.limits, self.now, self.sleep, self.calls = limits, now, sleep, []

    def wait(self):
        while True:
            t = self.now()
            longest = max(w for _, w in self.limits)
            self.calls = [c for c in self.calls if t - c < longest]
            delay = 0.0
            for count, window in self.limits:
                recent = [c for c in self.calls if t - c < window]
                if len(recent) >= count:
                    delay = max(delay, window - (t - recent[-count]))
            if delay <= 0:
                self.calls.append(t)
                return
            self.sleep(delay)


limiter = RateLimiter(LIMITS)


class KeyInvalid(Exception):
    """Raised on HTTP 401/403: the key is missing, expired or not allowed."""


class PuuidUndecryptable(Exception):
    """400 'Exception decrypting': the PUUID was issued to another Riot application (another key)."""


def route(platform: str) -> str:
    return PLATFORM_TO_CLUSTER.get(platform.lower(), "americas")


def get(url: str, api_key: str):
    """GET JSON. Retries 429 and network errors; returns None on 404 or other errors; raises KeyInvalid on 401/403."""
    for attempt in range(MAX_RETRIES):
        limiter.wait()
        try:
            resp = requests.get(url, headers={"X-Riot-Token": api_key}, timeout=20)
        except requests.exceptions.RequestException as e:
            logging.warning("Network error %s, retrying", type(e).__name__)
            time.sleep(5)
            continue
        if resp.status_code == 200:
            return resp.json()
        if resp.status_code == 429:
            time.sleep(int(resp.headers.get("Retry-After", 5)) + 1)
            continue
        if resp.status_code in (401, 403):
            raise KeyInvalid(f"HTTP {resp.status_code}: Riot API key invalid or expired")
        if resp.status_code == 404:
            return None
        if resp.status_code == 400 and "decrypting" in resp.text:
            raise PuuidUndecryptable("PUUID issued to another Riot key")
        logging.error("Riot API error: HTTP %s", resp.status_code)
        return None
    logging.error("Giving up on a request after %s retries", MAX_RETRIES)
    return None

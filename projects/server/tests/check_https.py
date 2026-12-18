"""Verify the public IP certificate, HTTP upgrade and read-only API without bypassing TLS."""

import http.client
import json
import ssl
from contextlib import closing

from deployment_env import public_host

HOST = public_host()
BASE = "https://" + HOST
SAMPLE = "590a3efd86f77437d351a25b"


def check_http():
    with closing(http.client.HTTPConnection(HOST, timeout=15)) as conn:
        path = "/health?sample=a%2Fb"
        conn.request("GET", path)
        response = conn.getresponse()
        assert response.status == 308
        assert response.getheader("Location") == BASE + path
        response.read()
        conn.request("GET", "/.well-known/acme-challenge/not-a-real-token")
        assert conn.getresponse().status == 404
    print("HTTP redirect and challenge isolation OK")


def check_tls():
    with closing(http.client.HTTPSConnection(HOST, timeout=60, context=ssl.create_default_context())) as conn:
        conn.connect()
        cert = conn.sock.getpeercert()
        assert ("IP Address", HOST) in cert["subjectAltName"]
        print(conn.sock.version(), cert["issuer"], cert["notAfter"], flush=True)

        def request(path, args=None, origin=BASE, expected=200):
            headers = {
                "Content-Type": "application/json",
                "X-Requested-With": "XMLHttpRequest",
                "Origin": origin,
            }
            body = json.dumps({"args": args}) if args is not None else None
            conn.request("POST" if body else "GET", path, body, headers)
            response = conn.getresponse()
            data = response.read()
            assert response.status == expected, (path, response.status)
            if expected == 200:
                result = json.loads(data.splitlines()[-1])
                assert not result.get("error"), path
                return result

        assert request("/health")["ready"]
        request("/api/status")
        search = "/api/run/data/search"
        request(search, {"query": "water"}, "http://" + HOST, 403)
        request(search, {"query": "water", "limit": 10})
        for mode in ("pve", "pvp", "pvps"):
            assert request(f"/api/market/history?item={SAMPLE}&mode={mode}")["mode"] == mode
            for command in ("route", "sell"):
                row = request("/api/run/price/" + command, {"mode": mode, "item_id": SAMPLE})
                assert row["result"]["context"]["mode"] == mode
            print(mode, "history, route, sell OK", flush=True)


if __name__ == "__main__":
    check_http()
    check_tls()

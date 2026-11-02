"""
scripts/check_deployment.py — Verify production deployment, TLS, and port boundaries.

Usage:
    python scripts/check_deployment.py --domain dealhunter.duckdns.org [--ip <vm_ip>]
"""
from __future__ import annotations

import argparse
import socket
import ssl
import sys
import urllib.error
import urllib.request


def check_dns(domain: str) -> str | None:
    try:
        ip = socket.gethostbyname(domain)
        print(f"✅ DNS Resolution: {domain} -> {ip}")
        return ip
    except Exception as exc:
        print(f"❌ DNS Resolution failed for {domain}: {exc}")
        return None


def check_tls_and_https(domain: str) -> bool:
    url = f"https://{domain}/health/live"
    try:
        ctx = ssl.create_default_context()
        req = urllib.request.Request(url, headers={"User-Agent": "DealHunterDeployCheck/1.0"})
        with urllib.request.urlopen(req, context=ctx, timeout=10.0) as resp:
            if resp.status == 200:
                print(f"✅ HTTPS & TLS Handshake: {url} returned HTTP 200 OK")
                return True
            else:
                print(f"⚠️ HTTPS & TLS Handshake: {url} returned HTTP {resp.status}")
                return False
    except Exception as exc:
        print(f"❌ HTTPS & TLS Handshake failed: {exc}")
        return False


def check_http_redirect(domain: str) -> bool:
    url = f"http://{domain}/"
    try:
        # Don't follow redirects automatically
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        opener = urllib.request.build_opener(NoRedirect)
        req = urllib.request.Request(url, headers={"User-Agent": "DealHunterDeployCheck/1.0"})
        try:
            resp = opener.open(req, timeout=5.0)
            status = resp.status
        except urllib.error.HTTPError as e:
            status = e.code

        if status in (301, 302, 308):
            print(f"✅ HTTP to HTTPS redirect active (HTTP {status})")
            return True
        else:
            print(f"⚠️ HTTP port 80 did not redirect (HTTP {status})")
            return False
    except Exception as exc:
        print(f"⚠️ HTTP redirect check warning: {exc}")
        return False


def check_private_port_not_exposed(ip: str, port: int = 8000) -> bool:
    """Verify that internal application port 8000 is NOT publicly reachable from outside."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(3.0)
    try:
        result = sock.connect_ex((ip, port))
        if result == 0:
            print(f"❌ SECURITY VIOLATION: Port {port} is publicly open on {ip}!")
            return False
        else:
            print(f"✅ Port {port} is closed/filtered to external internet (private app ingress verified)")
            return True
    except Exception:
        print(f"✅ Port {port} is closed/filtered to external internet")
        return True
    finally:
        sock.close()


def main():
    parser = argparse.ArgumentParser(description="Check Deal Hunter Bot Deployment")
    parser.add_argument("--domain", required=True, help="Public domain name")
    parser.add_argument("--ip", default=None, help="Server IP (auto-resolved from domain if omitted)")
    args = parser.parse_args()

    print("=== RUNNING DEPLOYMENT VERIFICATION ===")
    ip = args.ip or check_dns(args.domain)
    if not ip:
        print("❌ Cannot proceed without resolved IP.")
        sys.exit(1)

    dns_ok = True
    tls_ok = check_tls_and_https(args.domain)
    redirect_ok = check_http_redirect(args.domain)
    private_port_ok = check_private_port_not_exposed(ip, 8000)

    all_passed = dns_ok and tls_ok and redirect_ok and private_port_ok
    print("-" * 39)
    if all_passed:
        print("🎉 ALL DEPLOYMENT CONTRACTS VERIFIED!")
    else:
        print("⚠️ SOME DEPLOYMENT CHECKS FAILED OR INCOMPLETE.")
    print("=" * 39)
    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()

"""Shared affiliate conversion for queued and dashboard posts."""
import logging
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import config
from userbot.extrape_agent import get_sync_link, _trusted_affiliate_url

logger = logging.getLogger('dealbuddy')


def get_affiliate_link(original_url):
    try:
        parts = urlsplit(original_url)
        host = (parts.hostname or '').lower()
        if (parts.scheme not in ('http', 'https') or parts.username or parts.password
                or parts.port not in (None, 80, 443)
                or not (host == 'flipkart.com' or host.endswith('.flipkart.com')
                        or host in ('fkrt.it', 'fkrt.co'))):
            return None
    except (ValueError, TypeError):
        return None
    try:
        converted = get_sync_link(original_url)
        trusted = _trusted_affiliate_url(converted, original_url)
        if trusted:
            return trusted
    except Exception as exc:
        logger.warning('Affiliate conversion failed (%s)', type(exc).__name__)

    # Unvalidated affiliate query-parameter fallback is OFF by default.
    # ExtraPe returning a syntactically valid URL is link conversion, not guaranteed attribution.
    from database import db_manager
    try:
        db_fallback = db_manager.get_setting('AFFILIATE_PARAM_FALLBACK')
    except Exception:
        db_fallback = None

    if db_fallback is not None:
        fallback_enabled = db_fallback == 'ON'
    else:
        fallback_enabled = config._load_secret('AFFILIATE_PARAM_FALLBACK') == 'ON'

    if not fallback_enabled:
        logger.warning('Affiliate userbot conversion unavailable; query parameter fallback is disabled (OFF).')
        return None

    affid = config._load_secret('EXTRAPE_AFFID')
    if not affid or host in ('fkrt.it', 'fkrt.co'):
        logger.warning('No usable affiliate link; post held back.')
        return None
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query['affid'] = affid
    query['affExtParam1'] = config._load_secret('EXTRAPE_PARAM1')
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))

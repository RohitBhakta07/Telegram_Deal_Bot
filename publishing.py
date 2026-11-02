"""Serialize publication and retain successful delivery per channel with canonical repeat protection."""
import logging
import threading
import json
import time
import uuid

from database import db_manager
from database.outbox import (
    extract_product_key,
    claim_channel,
    mark_claim_sending,
    complete_claim_delivered,
    release_claim_failed,
    mark_claim_unknown,
)
from telegram.bot import send_telegram_deal_post_structured
from telegram.delivery_result import SendResult
from telegram.deal_media import post_deal_message

_publish_lock = threading.Lock()
logger = logging.getLogger('dealbuddy')


def publish_deal(deal, message, affiliate_link, category, post_type, can_send=None, job_id=None):
    from credential_recovery import require_usable_key
    require_usable_key()
    if not affiliate_link:
        return 0
    link = deal.get('link') or deal.get('original_link') or ''
    product_key = extract_product_key(link)
    if not job_id:
        job_id = f"pub_{uuid.uuid4().hex[:12]}"
    sent = 0
    with _publish_lock:
        for channel in db_manager.get_all_channels():
            channel_id = str(channel[0])
            if can_send is not None and not can_send():
                break

            # 1. Durable atomic per-product/per-channel claim
            acquired, claim_status = claim_channel(product_key, channel_id, job_id)
            if not acquired:
                logger.info('Channel %s skipped for product %s (claim status: %s)', channel_id, product_key, claim_status)
                continue

            # 2. Mark sending right before the network call
            if not mark_claim_sending(product_key, channel_id, job_id):
                logger.warning("Publication claim was lost; holding channel %s", channel_id)
                continue

            try:
                result = post_deal_message(send_telegram_deal_post_structured, channel_id, message, deal)
            except Exception as exc:
                logger.error('Channel delivery failed (%s)', type(exc).__name__)
                if isinstance(exc, (TimeoutError, ConnectionError)):
                    mark_claim_unknown(product_key, channel_id, job_id, f"Network exception: {type(exc).__name__}")
                else:
                    release_claim_failed(product_key, channel_id, job_id, type(exc).__name__)
                continue

            is_success = False
            msg_ids = []
            mg_id = None

            if result is True:
                is_success = True
            elif isinstance(result, SendResult):
                if result.outcome == 'delivered':
                    is_success = True
                    msg_ids = list(result.message_ids)
                    mg_id = result.media_group_id
                elif result.outcome == 'unknown':
                    logger.warning('Telegram Channel %s ambiguous/unknown delivery.', channel_id)
                    mark_claim_unknown(product_key, channel_id, job_id, result.error_code or "ambiguous delivery")
                    continue
                elif result.outcome == 'invalid_credentials':
                    logger.error('Telegram Bot Token 401 Unauthorized; stopping channel loop.')
                    release_claim_failed(product_key, channel_id, job_id, 'invalid_credentials')
                    break
                elif result.outcome == 'forbidden':
                    logger.warning('Telegram Channel %s forbidden (403).', channel_id)
                    release_claim_failed(product_key, channel_id, job_id, 'forbidden')
                    continue
                else:
                    logger.warning('Channel %s delivery outcome: %s', channel_id, result.outcome)
                    release_claim_failed(product_key, channel_id, job_id, result.error_code or result.outcome)
                    continue
            elif isinstance(result, dict) and result.get('ok') is True:
                is_success = True
                raw_res = result.get('result', [])
                if isinstance(raw_res, list):
                    msg_ids = [m.get('message_id') for m in raw_res if isinstance(m, dict) and 'message_id' in m]
                mg_id = result.get('media_group_id')
            else:
                release_claim_failed(product_key, channel_id, job_id, 'unrecognized_result')
                continue

            if is_success:
                complete_claim_delivered(
                    product_key, channel_id, job_id, msg_ids, mg_id, original_link=link
                )
                db_manager.save_deal(
                    deal.get('title', ''), link, affiliate_link,
                    category, deal.get('image', ''), post_type
                )
                sent += 1
                logger.info('Deal album delivered; channel receipt saved for %s (product=%s).', channel_id, product_key)
            else:
                release_claim_failed(product_key, channel_id, job_id, 'delivery_not_confirmed')
                logger.warning('Deal album failed for %s; channel remains eligible for retry.', channel_id)
    return sent

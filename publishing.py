"""Serialize publication and retain successful delivery per channel."""
import logging
import threading
import json
import time

from database import db_manager
from telegram.bot import send_telegram_deal_post_structured
from telegram.delivery_result import SendResult
from telegram.deal_media import post_deal_message

_publish_lock = threading.Lock()
logger = logging.getLogger('dealbuddy')


def publish_deal(deal, message, affiliate_link, category, post_type, can_send=None, job_id=None):
    if not affiliate_link:
        return 0
    link = deal.get('link') or deal.get('original_link') or ''
    sent = 0
    with _publish_lock:
        delivered = db_manager.delivered_channels(link)
        for channel in db_manager.get_all_channels():
            channel_id = str(channel[0])
            if can_send is not None and not can_send():
                break
            if channel_id in delivered:
                continue

            try:
                result = post_deal_message(send_telegram_deal_post_structured, channel_id, message, deal)
            except Exception as exc:
                logger.error('Channel delivery failed (%s)', type(exc).__name__)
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
                elif result.outcome == 'invalid_credentials':
                    logger.error('Telegram Bot Token 401 Unauthorized; stopping channel loop.')
                    break
                elif result.outcome == 'forbidden':
                    logger.warning('Telegram Channel %s forbidden (403).', channel_id)
                elif result.outcome == 'unknown':
                    logger.warning('Telegram Channel %s ambiguous/unknown delivery.', channel_id)
                else:
                    logger.warning('Channel %s delivery outcome: %s', channel_id, result.outcome)
            elif isinstance(result, dict) and result.get('ok') is True:
                is_success = True
                raw_res = result.get('result', [])
                if isinstance(raw_res, list):
                    msg_ids = [m.get('message_id') for m in raw_res if isinstance(m, dict) and 'message_id' in m]
                mg_id = result.get('media_group_id')

            if is_success:
                # Persist immediately, so a failure on the next channel is retryable.
                db_manager.record_channel_delivery(link, channel_id)
                db_manager.save_deal(
                    deal.get('title', ''), link, affiliate_link,
                    category, deal.get('image', ''), post_type
                )
                # Also save to delivery_receipts
                try:
                    conn = db_manager._get_connection()
                    cur = conn.cursor()
                    from database.outbox import extract_product_key
                    pkey = extract_product_key(link)
                    cur.execute("""
                        INSERT INTO delivery_receipts (
                            product_key, channel_id, job_id, delivered_at, message_ids, media_group_id, evidence_kind
                        ) VALUES (?, ?, ?, ?, ?, ?, 'telegram_verified')
                        ON CONFLICT(product_key, channel_id) DO UPDATE SET
                            delivered_at = excluded.delivered_at,
                            message_ids = excluded.message_ids,
                            media_group_id = excluded.media_group_id
                    """, (pkey, channel_id, job_id or f"direct_{int(time.time())}", time.time(), json.dumps(msg_ids), mg_id))
                    conn.commit()
                except Exception as rec_err:
                    logger.warning('Could not record delivery_receipts row: %s', rec_err)

                sent += 1
                logger.info('Deal album delivered; channel receipt saved for %s.', channel_id)
            else:
                logger.warning('Deal album failed for %s; channel remains eligible for retry.', channel_id)
    return sent

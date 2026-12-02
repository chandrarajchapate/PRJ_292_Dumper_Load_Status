"""Simulated multi-channel notification dispatch.

In a real deployment this module would call out to a Slack/Teams incoming
webhook, an SMTP relay, or an SMS gateway (Twilio/SNS). No outbound
network access or credentials exist in this environment, so `_send` logs
a structured notification record to the database instead — that single
function is the integration point a real deployment would swap out,
without touching any caller.
"""

import database

CRITICAL_CHANNELS = ["webhook", "email"]
WARN_CHANNELS = ["webhook"]


def _send(channel, level, message, dumper_id):
    # Real integration point, e.g.:
    #   requests.post(SLACK_WEBHOOK_URL, json={"text": message})
    #   smtplib.SMTP(...).sendmail(...)
    return database.insert_notification(level, channel, message, dumper_id)


def notify(level, message, dumper_id=None):
    """Fires a notification across the channels appropriate to its
    severity and returns the persisted notification records."""
    channels = CRITICAL_CHANNELS if level == "critical" else WARN_CHANNELS
    return [_send(channel, level, message, dumper_id) for channel in channels]

"""SNS dual format messages. Publish only after a successful conditional update."""

import json
import os


def publish(sns, trip, payload, sequence):
    topic = os.environ.get("SNS_TOPIC_ARN")
    if not topic:
        raise RuntimeError("SNS_TOPIC_ARN missing")
    notice = {
        "trip_id": trip["id"],
        "event_id": f"{trip['id']}#{sequence}",
        "alert_seq": sequence,
        "state": payload["state"],
        "interchange": trip["interchange_code"],
        "risk": payload,
    }
    text = (
        f"Fog Mode: {notice['state']} at {notice['interchange']}\n"
        f"Train {trip['leg1_no']} → {trip['leg2_no']}\n"
        f"Miss probability: {payload.get('p_miss', 'unknown')}\n"
        f"Details: {json.dumps(payload, ensure_ascii=False)}"
    )
    return sns.publish(
        TopicArn=topic,
        Subject=f"Fog Mode: {notice['state']}",
        MessageStructure="json",
        Message=json.dumps(
            {
                "default": json.dumps(notice),
                "email": text,
                "email-json": json.dumps(notice),
                "https": json.dumps(notice),
                "http": json.dumps(notice),
            }
        ),
    )

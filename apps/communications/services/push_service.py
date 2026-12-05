"""Push notification service for Firebase Cloud Messaging (FCM)."""

import logging
import os
import uuid
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.utils import timezone

from apps.communications.models import (
    DeviceToken,
    NotificationChannel,
    NotificationDelivery,
    NotificationEvent,
    NotificationStatus,
)

if TYPE_CHECKING:
    from apps.accounts.models import User
    from apps.institutions.models import Institution

logger = logging.getLogger(__name__)


class FCMMockClient:
    """Mock client for Firebase Cloud Messaging during local development and testing."""

    def send_to_token(
        self, token: str, title: str, body: str, data: dict[str, Any] | None = None
    ) -> tuple[bool, str | None, str | None]:
        if token.startswith("invalid_"):
            return False, None, "InvalidRegistration"
        message_id = f"projects/sms-fcm/messages/{uuid.uuid4().hex}"
        logger.info("[FCM PUSH] Token: %s... | Title: %s | Body: %s", token[:15], title, body)
        return True, message_id, None


class FirebaseAdminClient:
    """Production FCM client using Firebase Admin SDK."""

    def __init__(self, app: Any) -> None:
        self.app = app

    def send_to_token(
        self, token: str, title: str, body: str, data: dict[str, Any] | None = None
    ) -> tuple[bool, str | None, str | None]:
        from firebase_admin import exceptions, messaging

        data_payload = {str(k): str(v) for k, v in (data or {}).items()}
        data_payload.setdefault("title", title)
        data_payload.setdefault("body", body)
        category = data_payload.get("category", "general")
        channel_map = {
            "emergency": "emergency_channel",
            "attendance": "attendance_channel",
            "fees": "fees_channel",
            "academics": "academics_channel",
            "homework": "academics_channel",
            "chat": "notices_channel",
            "message": "notices_channel",
            "notices": "notices_channel",
            "general": "notices_channel",
        }
        channel_id = channel_map.get(category, "notices_channel")

        try:
            message = messaging.Message(
                notification=messaging.Notification(
                    title=title,
                    body=body,
                ),
                data=data_payload,
                token=token,
                android=messaging.AndroidConfig(
                    priority=(
                        "high"
                        if category in ("emergency", "attendance", "chat", "message")
                        else "normal"
                    ),
                    notification=messaging.AndroidNotification(
                        channel_id=channel_id,
                        sound="default",
                        default_vibrate_timings=True,
                    ),
                ),
                apns=messaging.APNSConfig(
                    payload=messaging.APNSPayload(
                        aps=messaging.Aps(sound="default", badge=1),
                    ),
                ),
            )
            msg_id = messaging.send(message, app=self.app)
            logger.info("[FCM PUSH] Delivered to token %s... | Message ID: %s", token[:15], msg_id)
            return True, msg_id, None
        except (messaging.UnregisteredError, messaging.SenderIdMismatchError) as exc:
            logger.warning("[FCM PUSH] Stale or invalid registration token %s: %s", token[:15], exc)
            return False, None, "InvalidRegistration"
        except exceptions.FirebaseError as exc:
            logger.error("[FCM PUSH] Firebase error sending to token %s: %s", token[:15], exc)
            return False, None, str(exc)
        except Exception as exc:
            logger.exception("[FCM PUSH] Unexpected error sending to token %s: %s", token[:15], exc)
            return False, None, str(exc)


def _initialize_fcm_client() -> Any:
    """Initialize Firebase Admin Client if credentials exist, else mock."""
    credentials_path = getattr(settings, "FIREBASE_CREDENTIALS_PATH", "")
    if credentials_path and os.path.exists(credentials_path):
        try:
            import firebase_admin
            from firebase_admin import credentials

            app_name = "school_ms_fcm"
            try:
                app = firebase_admin.get_app(app_name)
            except ValueError:
                cred = credentials.Certificate(credentials_path)
                app = firebase_admin.initialize_app(cred, name=app_name)
            logger.info("Firebase Admin initialized successfully using %s", credentials_path)
            return FirebaseAdminClient(app)
        except Exception as exc:
            logger.error("Failed to initialize Firebase Admin SDK: %s. Using FCMMockClient.", exc)
            return FCMMockClient()
    return FCMMockClient()


_fcm_client = _initialize_fcm_client()


def set_fcm_client(client: Any) -> None:
    """Override FCM client (e.g. in test suites)."""
    global _fcm_client
    _fcm_client = client


def get_fcm_client() -> Any:
    """Retrieve current FCM client."""
    return _fcm_client


def send_push_notification(
    institution: "Institution",
    user: "User",
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
    event: NotificationEvent | None = None,
    language: str = "bn",
) -> list[NotificationDelivery]:
    """Send a push notification to all active devices registered for a user."""
    tokens = DeviceToken.objects.filter(user=user, is_active=True)
    if not tokens.exists():
        logger.debug("No active device tokens found for user %s", user)
        # Create queued delivery for user notification history
        delivery = NotificationDelivery.objects.create(
            institution=institution,
            event=event,
            recipient_user=user,
            channel=NotificationChannel.PUSH,
            title=title,
            content=body,
            language=language,
            status=NotificationStatus.QUEUED,
            error_message="No registered FCM device tokens for user",
        )
        return [delivery]

    deliveries: list[NotificationDelivery] = []
    for device in tokens:
        success, msg_id, err = _fcm_client.send_to_token(
            token=device.token,
            title=title,
            body=body,
            data=data or {},
        )

        delivery = NotificationDelivery(
            institution=institution,
            event=event,
            recipient_user=user,
            channel=NotificationChannel.PUSH,
            title=title,
            content=body,
            language=language,
            provider_message_id=msg_id or "",
        )

        if success:
            delivery.status = NotificationStatus.SENT
            delivery.sent_at = timezone.now()
        else:
            delivery.status = NotificationStatus.FAILED
            delivery.error_message = err or "Push delivery failed"
            if err == "InvalidRegistration":
                device.is_active = False
                device.save(update_fields=["is_active"])

        delivery.save()
        deliveries.append(delivery)

    return deliveries

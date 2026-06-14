from django.db import DatabaseError

from django.db import models
from django.utils import timezone

from .models import BirthdaySchedule, Notification, User


def notification_context(request):
    user_id = request.session.get("user_id")

    if not user_id:
        return {
            "header_notifications": [],
            "header_notification_count": 0,
        }

    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        return {
            "header_notifications": [],
            "header_notification_count": 0,
        }

    try:
        now = timezone.localtime()
        due_items = BirthdaySchedule.objects.select_related("birthday__user", "sender").filter(
            is_sent=False
        ).filter(
            models.Q(schedule_date__lt=now.date()) |
            models.Q(schedule_date=now.date(), scheduled_time__lte=now.time())
        )
        for item in due_items:
            Notification.objects.create(
                sender=item.sender,
                recipient=item.birthday.user,
                module="birthday",
                title="You received a birthday wish",
                message=item.message,
                action_url="/notifications/",
                reference_type="birthday_schedule",
                reference_id=item.id,
            )
            item.is_sent = True
            item.save(update_fields=["is_sent"])

        notifications = Notification.objects.filter(recipient=user)
        return {
            "header_notifications": notifications[:5],
            "header_notification_count": notifications.filter(is_read=False).count(),
        }
    except DatabaseError:
        return {
            "header_notifications": [],
            "header_notification_count": 0,
        }

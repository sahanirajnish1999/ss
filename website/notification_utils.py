from .models import Notification


def create_notification(
    recipient,
    title,
    message,
    module='general',
    sender=None,
    action_url='',
    reference_type='',
    reference_id=None,
):
    if not recipient:
        return None

    return Notification.objects.create(
        sender=sender,
        recipient=recipient,
        module=module,
        title=title,
        message=message,
        action_url=action_url,
        reference_type=reference_type,
        reference_id=reference_id,
    )

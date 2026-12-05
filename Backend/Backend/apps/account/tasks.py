"""账号相关异步任务(Celery)。"""

from __future__ import annotations

import logging
from typing import Any

from django.conf import settings
from django.core.mail import send_mail

from Backend.celery_app import celery_app

logger = logging.getLogger(__name__)


def _send_reset_email(recipient: str, username: str, reset_token: str) -> int:
    ttl_minutes = max(1, int(getattr(settings, "PASSWORD_RESET_TOKEN_TTL_SECONDS", 900)) // 60)
    return send_mail(
        subject="密码重置验证码",
        message=(
            f"您好 {username}，您正在申请重置密码。"
            f"一次性重置令牌：{reset_token}（{ttl_minutes} 分钟内有效，如非本人操作请忽略）。"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[recipient],
        fail_silently=False,
    )


@celery_app.task(
    bind=True,
    name="account.send_password_reset_email",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def send_password_reset_email_task(
    self: Any, recipient: str, username: str, reset_token: str
) -> int:
    """异步投递密码重置邮件,避免 SMTP 握手阻塞 Gunicorn 工作线程。"""
    return _send_reset_email(recipient, username, reset_token)


def dispatch_password_reset_email(recipient: str, username: str, reset_token: str) -> None:
    """将密码重置邮件投递给 Celery Worker;本地单测或未配置 Broker 时安全同步回退。"""
    broker_url = str(getattr(settings, "CELERY_BROKER_URL", "") or "").strip()
    always_eager = bool(getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False))
    if not broker_url or always_eager:
        try:
            _send_reset_email(recipient, username, reset_token)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Password reset email delivery failed: %s", type(exc).__name__)
        return

    try:
        send_password_reset_email_task.delay(recipient, username, reset_token)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to enqueue password reset email task: %s", type(exc).__name__)

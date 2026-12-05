"""
ASGI config for Backend project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

# Backend.settings 是只含各环境模块的包,不能直接作为 settings;
# 默认使用开发环境,部署时通过 DJANGO_SETTINGS_MODULE 指定 test/prod。
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "Backend.settings.dev")

application = get_asgi_application()

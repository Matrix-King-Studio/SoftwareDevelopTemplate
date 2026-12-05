"""平台用户与账号创建。"""

import unicodedata
from typing import Any

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.db import models

from Backend.models import BaseModel


class UserManager(models.Manager["User"]):
    def create_user(
        self,
        username: str,
        password: str | None = None,
        **extra_fields: Any,
    ) -> "User":
        if not username:
            raise ValueError("用户名不能为空")
        user = self.model(
            username=unicodedata.normalize("NFKC", username),
            **extra_fields,
        )
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(BaseModel):
    """使用用户名和密码登录的账号。"""

    username = models.CharField(
        max_length=150, unique=True, validators=[UnicodeUsernameValidator()], verbose_name="用户名"
    )
    password = models.CharField(max_length=128, verbose_name="密码")
    token_version = models.PositiveIntegerField(default=1, verbose_name="令牌版本")
    objects = UserManager()

    class Meta:
        db_table = "t_user"
        verbose_name = "平台用户"
        verbose_name_plural = verbose_name

    def __str__(self) -> str:
        return self.username

    @property
    def is_authenticated(self) -> bool:
        return True

    def set_password(self, raw_password: str | None) -> None:
        self.password = make_password(raw_password)

    def check_password(self, raw_password: str) -> bool:
        def upgrade_hash(password: str) -> None:
            self.set_password(password)
            self.save(update_fields=["password"])

        return check_password(raw_password, self.password, setter=upgrade_hash)

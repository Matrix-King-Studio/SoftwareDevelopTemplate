"""
JWT 令牌服务。

本项目采用 JWT 双令牌 + 独立令牌版本 + 一次性刷新轮换方案:

- ``access_token``：短效令牌,用于接口鉴权
- ``refresh_token``：长效令牌,用于续签并轮换新的令牌对
- 令牌绑定账号独立的 ``token_version``（而非 ``updated_time``）：修改用户普通资料不会踢下线；
  登出、改密或检测到 refresh 重放时原子递增 ``token_version``,使此前签发的所有令牌立即失效
- 每次刷新成功都会在缓存中标记旧 ``refresh_token`` 的 ``jti`` 为已使用,并返回新的 ``refresh_token``；
  若已使用过的 ``refresh_token`` 再次出现(重放/盗用),立即撤销该用户全部令牌

令牌载荷(payload)字段:
    access:  token_type / user_id / token_version / username / exp / iat / jti
    refresh: token_type / user_id / token_version / exp / iat / jti

依赖 settings 配置项(见 settings/base.py 的 JWT 段):
- ``JWT_SECRET_KEY``：签名密钥(默认回退到 SECRET_KEY)
- ``JWT_ALGORITHM``：签名算法,默认 HS256
- ``JWT_ACCESS_TOKEN_TTL_MINUTES``：access 有效期(分钟),默认 30
- ``JWT_REFRESH_TOKEN_TTL_DAYS``：refresh 有效期(天),默认 7
- ``JWT_USER_CACHE_TTL_SECONDS``：用户状态缓存秒数(默认 0 实时查库;生产可调大降低 DB 读压)
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from django.conf import settings
from django.core.cache import cache
from django.db.models import F

from account.models import User

logger = logging.getLogger(__name__)

# JWT 的 exp/iat 使用 UTC 绝对时间点
UTC = timezone(timedelta(0))

_REFRESH_USED_KEY_PREFIX = "jwt:refresh:used:"
_USER_STATE_CACHE_PREFIX = "jwt:user_state:"


class UserDisabledTokenError(jwt.InvalidTokenError):
    """令牌对应账号已被停用或软删除,前端应直接退出而非尝试刷新令牌。"""


def _secret_key():
    """JWT 签名密钥,未单独配置时回退到 Django SECRET_KEY。"""
    return getattr(settings, "JWT_SECRET_KEY", None) or settings.SECRET_KEY


def _algorithm():
    return getattr(settings, "JWT_ALGORITHM", "HS256")


def _access_ttl_minutes():
    return getattr(settings, "JWT_ACCESS_TOKEN_TTL_MINUTES", 30)


def _refresh_ttl_days():
    return getattr(settings, "JWT_REFRESH_TOKEN_TTL_DAYS", 7)


def _user_cache_ttl_seconds() -> int:
    return max(0, int(getattr(settings, "JWT_USER_CACHE_TTL_SECONDS", 0)))


def _user_cache_key(user_id: int | str) -> str:
    return f"{_USER_STATE_CACHE_PREFIX}{user_id}"


def _refresh_used_key(jti: str) -> str:
    return f"{_REFRESH_USED_KEY_PREFIX}{jti}"


class TokenService:
    """负责 access / refresh 令牌的签发、解析、轮换与失效。"""

    access_required_claims = ["token_type", "user_id", "token_version", "exp", "iat", "jti"]
    refresh_required_claims = access_required_claims

    # ── 过期时间计算 ──

    @classmethod
    def _expires_in(cls):
        """access token 过期秒数,随令牌一并返回给前端。"""
        return int(_access_ttl_minutes() * 60)

    @classmethod
    def _remaining_ttl_seconds(cls, payload: dict) -> int:
        """计算令牌剩余有效秒数(至少 1 秒),用于设置缓存中 jti 黑名单过期时间。"""
        exp = payload.get("exp")
        if isinstance(exp, int | float):
            remaining = int(exp - datetime.now(UTC).timestamp())
            return max(1, remaining)
        return max(1, int(timedelta(days=max(1, _refresh_ttl_days())).total_seconds()))

    # ── 用户状态读取(可选 Redis 缓存) ──

    @classmethod
    def _load_user(cls, user_id: int | str) -> User | None:
        ttl = _user_cache_ttl_seconds()
        if ttl > 0:
            cached = cache.get(_user_cache_key(user_id))
            if isinstance(cached, dict):
                cached_user = User(
                    id=cached["id"],
                    username=cached["username"],
                    is_delete=cached["is_delete"],
                    token_version=cached["token_version"],
                )
                cached_user._state.adding = False
                return cached_user
            if cached == "__missing__":
                return None

        user = (
            User.objects.only("id", "username", "is_delete", "token_version")
            .filter(id=user_id)
            .first()
        )
        if ttl > 0:
            if user is None:
                cache.set(_user_cache_key(user_id), "__missing__", timeout=min(ttl, 30))
            else:
                cache.set(
                    _user_cache_key(user_id),
                    {
                        "id": user.id,
                        "username": user.username,
                        "is_delete": user.is_delete,
                        "token_version": user.token_version,
                    },
                    timeout=ttl,
                )
        return user

    @classmethod
    def invalidate_user_cache(cls, user_id: int | str) -> None:
        """账号状态或令牌版本变更后主动清除缓存。"""
        cache.delete(_user_cache_key(user_id))

    # ── 编解码 ──

    @classmethod
    def _encode(cls, payload):
        return jwt.encode(payload, _secret_key(), algorithm=_algorithm())

    @classmethod
    def _build_payload(cls, user, token_type):
        """构建统一 JWT 载荷。"""
        issued_at = datetime.now(UTC)
        expire_at = (
            issued_at + timedelta(minutes=_access_ttl_minutes())
            if token_type == "access"
            else issued_at + timedelta(days=_refresh_ttl_days())
        )
        payload = {
            "token_type": token_type,
            "user_id": user.id,
            "token_version": user.token_version,
            "exp": expire_at,
            "iat": issued_at,
            "jti": uuid4().hex,
        }
        if token_type == "access":
            payload["username"] = user.username
        return payload

    @classmethod
    def _decode(cls, token, required_claims, token_type, *, include_user=False):
        """解码 JWT,并校验令牌类型、账号有效性与令牌版本。

        Raises
        ------
        jwt.InvalidTokenError
            类型不符、用户不可用或令牌版本与当前账号不一致时抛出。
            (``jwt.ExpiredSignatureError`` 是其子类,由调用方区分处理)
        """
        payload = jwt.decode(
            token,
            _secret_key(),
            algorithms=[_algorithm()],
            options={"require": required_claims},
        )
        if payload.get("token_type") != token_type:
            raise jwt.InvalidTokenError(f"invalid {token_type} token type")

        user_id = payload.get("user_id")
        if not isinstance(user_id, int | str):
            raise jwt.InvalidTokenError("user not found")
        user = cls._load_user(user_id)
        if user is None:
            raise jwt.InvalidTokenError("user not found")
        if user.is_delete:
            raise UserDisabledTokenError("user disabled")
        if user.token_version != payload.get("token_version"):
            raise jwt.InvalidTokenError("token version mismatch")

        if include_user:
            return payload, user
        return payload

    # ── 对外签发 ──

    @classmethod
    def build_access_token(cls, user):
        """签发 access token。"""
        return cls._encode(cls._build_payload(user, "access"))

    @classmethod
    def build_refresh_token(cls, user):
        """签发 refresh token。"""
        return cls._encode(cls._build_payload(user, "refresh"))

    @classmethod
    def issue_token_pair(cls, user):
        """签发 access + refresh 令牌对。

        Returns
        -------
        dict
            ``{"access_token", "refresh_token", "expires_in"}``
        """
        return {
            "access_token": cls.build_access_token(user),
            "refresh_token": cls.build_refresh_token(user),
            "expires_in": cls._expires_in(),
        }

    # ── 对外解析 ──

    @classmethod
    def parse_access_token(cls, token):
        """解析 access token,返回 payload。"""
        return cls._decode(token, cls.access_required_claims, "access")

    @classmethod
    def parse_access_token_with_user(cls, token):
        """解析 access token,返回 ``(payload, user)``。"""
        return cls._decode(token, cls.access_required_claims, "access", include_user=True)

    @classmethod
    def parse_refresh_token(cls, token):
        """解析 refresh token,返回 payload。"""
        return cls._decode(token, cls.refresh_required_claims, "refresh")

    # ── 轮换与失效 ──

    @classmethod
    def rotate_refresh_token(cls, raw_refresh_token):
        """使用 refresh token 一次性轮换新的令牌对。

        - 每次成功刷新都会将旧 refresh 的 ``jti`` 写入缓存标记为已消费,并签发新的
          ``access_token`` 与 ``refresh_token``
        - 若同一个 ``refresh_token`` 被重复提交(疑似泄露/重放),立即吊销该用户所有令牌

        Returns
        -------
        dict | None
            成功返回 ``{"access_token", "refresh_token", "expires_in"}``;
            refresh 无效/过期/已撤销/重放时返回 None。
        """
        try:
            payload, user = cls._decode(
                raw_refresh_token, cls.refresh_required_claims, "refresh", include_user=True
            )
        except jwt.InvalidTokenError:
            return None

        jti = str(payload.get("jti", ""))
        if not jti:
            return None

        ttl_seconds = cls._remaining_ttl_seconds(payload)
        marked_as_new = cache.add(_refresh_used_key(jti), "1", timeout=ttl_seconds)
        if not marked_as_new:
            logger.warning("Refresh token replay detected for user_id=%s, revoking tokens", user.pk)
            cls.revoke_user_tokens(user)
            return None

        return cls.issue_token_pair(user)

    @classmethod
    def revoke_user_tokens(cls, user):
        """原子递增账号令牌版本,使该用户此前签发的所有令牌立即失效。"""
        db_alias = user._state.db or "default"
        updated = (
            User.objects.using(db_alias)
            .filter(pk=user.pk)
            .update(token_version=F("token_version") + 1)
        )
        cls.invalidate_user_cache(user.pk)
        return bool(updated)

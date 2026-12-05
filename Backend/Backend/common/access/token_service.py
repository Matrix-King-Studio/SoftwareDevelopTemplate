"""
JWT 令牌与多设备会话服务。

本项目采用 JWT 双令牌 + 独立令牌版本 + Redis 会话索引 + 一次性刷新轮换方案:

- ``access_token``：短效令牌,用于接口鉴权
- ``refresh_token``：长效令牌,用于续签并轮换新的令牌对
- 每个登录设备分配唯一 ``sid``(session_id)并登记在缓存会话索引中:
  - 支持查看在线设备列表(``list_user_sessions``)与单设备精准踢出(``revoke_session``)
  - 登出默认仅撤销当前设备 ``sid``,传 ``all_devices=True`` 或改密/重置密码时递增
    ``token_version`` 使全部设备令牌立即失效
- 每次刷新成功都会在缓存中标记旧 ``refresh_token`` 的 ``jti`` 为已消费,并返回新的令牌对；
  若已消费的 ``refresh_token`` 再次出现(重放/盗用),立即撤销该用户全部令牌
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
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
_USER_SESSIONS_PREFIX = "jwt:sessions:"
_SESSION_REVOKED_PREFIX = "jwt:session:revoked:"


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


def _refresh_ttl_seconds() -> int:
    return max(60, int(timedelta(days=max(1, _refresh_ttl_days())).total_seconds()))


def _user_cache_ttl_seconds() -> int:
    return max(0, int(getattr(settings, "JWT_USER_CACHE_TTL_SECONDS", 0)))


def _user_cache_key(user_id: int | str) -> str:
    return f"{_USER_STATE_CACHE_PREFIX}{user_id}"


def _refresh_used_key(jti: str) -> str:
    return f"{_REFRESH_USED_KEY_PREFIX}{jti}"


def _sessions_key(user_id: int | str) -> str:
    return f"{_USER_SESSIONS_PREFIX}{user_id}"


def _session_revoked_key(sid: str) -> str:
    return f"{_SESSION_REVOKED_PREFIX}{sid}"


class TokenService:
    """负责 access / refresh 令牌的签发、解析、轮换、会话管理与失效。"""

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
        return _refresh_ttl_seconds()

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

    # ── 多设备会话索引 ──

    @classmethod
    def _prune_sessions(cls, sessions: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        now_ts = datetime.now(UTC).timestamp()
        active: dict[str, dict[str, Any]] = {}
        for sid, meta in sessions.items():
            expires_ts = float(meta.get("expires_ts", 0))
            if expires_ts > now_ts and not cache.get(_session_revoked_key(sid)):
                active[sid] = meta
        return active

    @classmethod
    def _register_session(
        cls,
        user: User,
        sid: str,
        *,
        device: str = "",
        ip: str = "",
    ) -> None:
        now_dt = datetime.now(UTC)
        expire_dt = now_dt + timedelta(days=max(1, _refresh_ttl_days()))
        raw = cache.get(_sessions_key(user.pk))
        sessions = cls._prune_sessions(raw if isinstance(raw, dict) else {})
        existing = sessions.get(sid)
        sessions[sid] = {
            "sid": sid,
            "device": (device or (existing or {}).get("device") or "unknown")[:200],
            "ip": (ip or (existing or {}).get("ip") or "-")[:64],
            "created_at": (existing or {}).get("created_at") or now_dt.isoformat(),
            "last_active_at": now_dt.isoformat(),
            "expires_ts": expire_dt.timestamp(),
        }
        cache.set(_sessions_key(user.pk), sessions, timeout=_refresh_ttl_seconds())

    @classmethod
    def list_user_sessions(
        cls,
        user: User,
        *,
        current_sid: str | None = None,
    ) -> list[dict[str, Any]]:
        """返回指定用户当前活跃的设备会话列表(按最近活跃时间倒序)。"""
        raw = cache.get(_sessions_key(user.pk))
        sessions = cls._prune_sessions(raw if isinstance(raw, dict) else {})
        if isinstance(raw, dict) and len(sessions) != len(raw):
            cache.set(_sessions_key(user.pk), sessions, timeout=_refresh_ttl_seconds())

        items = [
            {
                "sid": meta["sid"],
                "device": meta.get("device", "unknown"),
                "ip": meta.get("ip", "-"),
                "created_at": meta.get("created_at", ""),
                "last_active_at": meta.get("last_active_at", ""),
                "is_current": bool(current_sid and meta["sid"] == current_sid),
            }
            for meta in sessions.values()
        ]
        items.sort(key=lambda item: item["last_active_at"], reverse=True)
        return items

    @classmethod
    def revoke_session(cls, user: User, sid: str) -> bool:
        """精准撤销单个设备会话,不影响同一用户的其他已登录设备。"""
        if not sid:
            return False
        raw = cache.get(_sessions_key(user.pk))
        sessions = raw if isinstance(raw, dict) else {}
        existed = sid in sessions
        if existed:
            sessions.pop(sid, None)
            cache.set(_sessions_key(user.pk), sessions, timeout=_refresh_ttl_seconds())
        # 无论会话索引是否过期,都写入吊销标记确保该 sid 的令牌立即可拒
        cache.set(_session_revoked_key(sid), "1", timeout=_refresh_ttl_seconds())
        return existed

    # ── 编解码 ──

    @classmethod
    def _encode(cls, payload):
        return jwt.encode(payload, _secret_key(), algorithm=_algorithm())

    @classmethod
    def _build_payload(cls, user, token_type, *, session_id: str | None = None):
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
        if session_id:
            payload["sid"] = session_id
        if token_type == "access":
            payload["username"] = user.username
        return payload

    @classmethod
    def _decode(cls, token, required_claims, token_type, *, include_user=False):
        """解码 JWT,并校验令牌类型、单设备会话吊销状态、账号有效性与令牌版本。"""
        payload = jwt.decode(
            token,
            _secret_key(),
            algorithms=[_algorithm()],
            options={"require": required_claims},
        )
        if payload.get("token_type") != token_type:
            raise jwt.InvalidTokenError(f"invalid {token_type} token type")

        sid = payload.get("sid")
        if isinstance(sid, str) and sid and cache.get(_session_revoked_key(sid)):
            raise jwt.InvalidTokenError("session revoked")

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
    def build_access_token(cls, user, *, session_id: str | None = None):
        """签发 access token。"""
        return cls._encode(cls._build_payload(user, "access", session_id=session_id))

    @classmethod
    def build_refresh_token(cls, user, *, session_id: str | None = None):
        """签发 refresh token。"""
        return cls._encode(cls._build_payload(user, "refresh", session_id=session_id))

    @classmethod
    def issue_token_pair(
        cls,
        user: User,
        *,
        device: str = "",
        ip: str = "",
        session_id: str | None = None,
    ):
        """签发绑定到设备会话 ``sid`` 的 access + refresh 令牌对。"""
        sid = session_id or uuid4().hex
        cls._register_session(user, sid, device=device, ip=ip)
        return {
            "access_token": cls.build_access_token(user, session_id=sid),
            "refresh_token": cls.build_refresh_token(user, session_id=sid),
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
    def rotate_refresh_token(cls, raw_refresh_token, *, device: str = "", ip: str = ""):
        """使用 refresh token 一次性轮换新的令牌对并延续同一设备会话。

        若同一个 ``refresh_token`` 被重复提交(疑似泄露/重放),立即吊销该用户全部令牌。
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

        sid = payload.get("sid")
        return cls.issue_token_pair(
            user,
            device=device,
            ip=ip,
            session_id=sid if isinstance(sid, str) and sid else None,
        )

    @classmethod
    def revoke_user_tokens(cls, user):
        """原子递增账号令牌版本并清理全部活跃会话,使该用户所有端令牌立即失效。"""
        db_alias = user._state.db or "default"
        updated = (
            User.objects.using(db_alias)
            .filter(pk=user.pk)
            .update(token_version=F("token_version") + 1)
        )
        cache.delete(_sessions_key(user.pk))
        cls.invalidate_user_cache(user.pk)
        return bool(updated)

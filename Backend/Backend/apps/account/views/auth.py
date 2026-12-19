"""
账户认证接口。

提供注册、登录、获取当前用户、登出、刷新令牌五个接口,
全部继承 ``StandardAPIView``,响应统一为 ``{code, message, data, requestId}``。

认证方案:纯 JWT(access + refresh),见 Backend/framework/access/token_service.py。
接口路径在 account/urls.py 中映射,与前端 src/api/modules/account.ts 对齐。
"""

import logging
import unicodedata

from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle

from account.models import User
from account.serializers import (
    AuthTokensEnvelopeSerializer,
    ChangePasswordSerializer,
    EmptyEnvelopeSerializer,
    LoginSerializer,
    LogoutSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    RefreshTokenEnvelopeSerializer,
    RefreshTokenSerializer,
    RegisterSerializer,
    SessionListEnvelopeSerializer,
    UserInfoEnvelopeSerializer,
    UserInfoSerializer,
)
from account.tasks import dispatch_password_reset_email
from Backend.framework.access.login_guard import (
    clear_login_failures,
    is_account_locked,
    record_login_failure,
)
from Backend.framework.access.password_reset import (
    consume_password_reset_token,
    create_password_reset_token,
)
from Backend.framework.access.token_service import TokenService
from Backend.framework.api.error_codes import ErrorCode
from Backend.framework.api.schema import api_responses
from Backend.framework.api.views import StandardAPIView
from Backend.framework.logging.middleware import _get_client_ip

# 预计算的虚拟密码哈希:当用户名不存在时执行一次等耗时哈希比对,防止时序侧信道枚举用户名。
_DUMMY_PASSWORD_HASH = make_password("dummy-timing-guard-password")
# 安全审计日志(独立 logger,不受生产 REQUEST_LOG_SUCCESS_MIN_DURATION_MS 慢请求阈值过滤)。
audit_logger = logging.getLogger("security.audit")


def _audit(event: str, request, *, user_id=None, username: str = "", **extra) -> None:
    """记录关键账号安全事件(登录/登出/改密/重置/踢设备/锁定),确保生产可追溯。"""
    ip = _get_client_ip(request)
    safe_user = str(username).replace("\r", "").replace("\n", "")[:150]
    parts = [f"event={event}", f"ip={ip}"]
    if user_id is not None:
        parts.append(f"user_id={user_id}")
    if safe_user:
        parts.append(f"username={safe_user}")
    for key, val in extra.items():
        if val is not None and val != "":
            parts.append(f"{key}={val}")
    audit_logger.info(" ".join(parts))


def _client_meta(request):
    """提取设备描述(User-Agent)与客户端真实 IP,用于记录多设备登录会话。"""
    device = str(request.META.get("HTTP_USER_AGENT", "") or "unknown")[:200]
    ip = _get_client_ip(request)
    return device, ip


def _login_payload(user, request=None):
    """构建登录/注册成功的统一返回数据:令牌对 + 用户信息。

    结构对应前端 ``AuthTokens``:``{access_token, refresh_token, expires_in, user}``。
    """
    device, ip = _client_meta(request) if request is not None else ("unknown", "-")
    tokens = TokenService.issue_token_pair(user, device=device, ip=ip)
    tokens["user"] = UserInfoSerializer(user).data
    return tokens


class RegisterView(StandardAPIView):
    """
    用户注册。

    URL: POST /auth/registration/
    认证: 无需认证(公开接口)

    请求参数(Body):
        - username (str, 必传): 用户名,唯一
        - email (str, 可选): 绑定邮箱(用于密码重置)
        - password1 (str, 必传): 密码,至少 8 位,不能过于常见、全为数字或与用户名相似
        - password2 (str, 必传): 确认密码,需与 password1 一致

    限流: register 作用域(默认 5/min)

    返回:
        成功(200): data 包含 access_token / refresh_token / expires_in / user
        失败(400): 用户名已存在、两次密码不一致、密码不符合规则等
        失败(429): 请求过于频繁
    """

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "register"

    @extend_schema(
        tags=["account"],
        summary="用户注册",
        request=RegisterSerializer,
        responses=api_responses(AuthTokensEnvelopeSerializer, 400, 429),
        auth=[],
    )
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        _audit("auth.register", request, user_id=user.pk, username=user.username)
        return self.success(_login_payload(user, request), message="注册成功")


class LoginView(StandardAPIView):
    """
    用户登录(用户名 + 密码)。

    URL: POST /auth/login/
    认证: 无需认证(公开接口)
    限流: login 作用域(默认 10/min)

    请求参数(Body):
        - username (str, 必传): 用户名
        - password (str, 必传): 密码

    返回:
        成功(200): data 包含 access_token / refresh_token / expires_in / user
        失败(400): 用户名或密码错误
        失败(403): 账号已停用
    """

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    @extend_schema(
        tags=["account"],
        summary="用户登录",
        request=LoginSerializer,
        responses=api_responses(AuthTokensEnvelopeSerializer, 400, 403, 429),
        auth=[],
    )
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        username = unicodedata.normalize("NFKC", serializer.validated_data["username"])
        password = serializer.validated_data["password"]

        if is_account_locked(username):
            _audit("auth.login.locked", request, username=username)
            return self.error(
                "连续登录失败次数过多，账号已临时锁定，请稍后再试",
                status_code=429,
                error_code=ErrorCode.AUTH_ACCOUNT_LOCKED,
            )

        user = User.objects.filter(username=username).first()
        if user is None:
            # 平衡“用户不存在”与“密码错误”的响应耗时,避免用户名枚举
            check_password(password, _DUMMY_PASSWORD_HASH)
            locked = record_login_failure(username)
            _audit(
                "auth.login.failed", request, username=username, reason="not_found", locked=locked
            )
            return self.error("用户名或密码错误", error_code=ErrorCode.AUTH_INVALID_CREDENTIALS)
        if not user.check_password(password):
            locked = record_login_failure(username)
            _audit(
                "auth.login.failed",
                request,
                user_id=user.pk,
                username=user.username,
                reason="bad_password",
                locked=locked,
            )
            return self.error("用户名或密码错误", error_code=ErrorCode.AUTH_INVALID_CREDENTIALS)
        if user.is_delete:
            _audit("auth.login.disabled", request, user_id=user.pk, username=user.username)
            return self.error(
                "账号已停用", status_code=403, error_code=ErrorCode.AUTH_USER_DISABLED
            )

        clear_login_failures(username)
        _audit("auth.login.success", request, user_id=user.pk, username=user.username)
        return self.success(_login_payload(user, request), message="登录成功")


class CurrentUserView(StandardAPIView):
    """
    获取当前登录用户信息。

    URL: GET /auth/user/
    认证: 需要 access token

    返回:
        成功(200): data 为当前用户信息(UserInfo)
        失败(401): 未登录或 token 无效/过期
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["account"],
        summary="获取当前登录用户信息",
        responses=api_responses(UserInfoEnvelopeSerializer, 401),
    )
    def get(self, request):
        return self.success(UserInfoSerializer(request.user).data, message="查询成功")


class LogoutView(StandardAPIView):
    """
    退出登录。

    URL: POST /auth/logout/
    认证: 需要 access token

    默认按当前 JWT 载荷中的 ``sid`` 精准吊销当前设备会话;传入 ``all_devices=true`` 时
    递增账号 ``token_version`` 使所有设备的 access / refresh token 立即失效。

    返回:
        成功(200): message="退出成功"
        失败(401): 未登录或 token 无效/过期
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["account"],
        summary="退出登录",
        request=LogoutSerializer,
        responses=api_responses(EmptyEnvelopeSerializer, 400, 401),
    )
    def post(self, request):
        serializer = LogoutSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        all_devices = serializer.validated_data.get("all_devices", False)
        current_sid = request.auth.get("sid") if isinstance(request.auth, dict) else None
        if all_devices or not current_sid:
            TokenService.revoke_user_tokens(request.user)
            _audit(
                "auth.logout.all", request, user_id=request.user.pk, username=request.user.username
            )
        else:
            TokenService.revoke_session(request.user, current_sid, force=True)
            _audit(
                "auth.logout.session",
                request,
                user_id=request.user.pk,
                username=request.user.username,
                sid=current_sid[:8],
            )
        return self.success(message="退出成功")


class RefreshTokenView(StandardAPIView):
    """
    使用 refresh token 续签 access token。

    URL: POST /auth/token/refresh/
    认证: 无需 access token,使用 refresh token

    请求参数(Body):
        - refresh_token (str, 必传): 登录时返回的 refresh token

    限流: token_refresh 作用域(默认 20/min)

    返回:
        成功(200): data 包含轮换后的新 access_token、refresh_token 及 expires_in
        失败(401): refresh_token 无效、已过期或已撤销
        失败(429): 请求过于频繁
    """

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "token_refresh"

    @extend_schema(
        tags=["account"],
        summary="刷新并轮换令牌",
        request=RefreshTokenSerializer,
        responses=api_responses(RefreshTokenEnvelopeSerializer, 400, 401, 429),
        auth=[],
    )
    def post(self, request):
        serializer = RefreshTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        device, ip = _client_meta(request)
        payload = TokenService.rotate_refresh_token(
            serializer.validated_data["refresh_token"], device=device, ip=ip
        )
        if payload is None:
            return self.error(
                "refresh_token 无效、已过期或已撤销",
                status_code=401,
                error_code=ErrorCode.AUTH_REFRESH_INVALID,
            )
        return self.success(payload, message="刷新成功")


class ChangePasswordView(StandardAPIView):
    """
    修改当前登录用户密码。

    URL: POST /auth/password/change/
    认证: 需要 access token

    修改密码后递增 ``token_version`` 使所有旧会话失效,同时签发新令牌对供当前会话平滑续用。
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password_change"

    @extend_schema(
        tags=["account"],
        summary="修改当前登录用户密码",
        request=ChangePasswordSerializer,
        responses=api_responses(AuthTokensEnvelopeSerializer, 400, 401, 429),
    )
    def post(self, request):
        user = User.objects.filter(pk=request.user.pk).first()
        if user is None or user.is_delete:
            return self.error(
                "账号已停用", status_code=401, error_code=ErrorCode.AUTH_USER_DISABLED
            )

        serializer = ChangePasswordSerializer(data=request.data, context={"user": user})
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            user.set_password(serializer.validated_data["new_password1"])
            user.updated_by = user.pk
            user.save(update_fields=["password", "updated_by", "updated_time"])
            TokenService.revoke_user_tokens(user)
        user.refresh_from_db(fields=["token_version"])
        clear_login_failures(user.username)
        _audit("auth.password.change", request, user_id=user.pk, username=user.username)
        return self.success(_login_payload(user, request), message="密码修改成功")


class SessionListView(StandardAPIView):
    """查询当前账号的所有在线设备会话。URL: GET /auth/sessions/"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["account"],
        summary="获取当前账号活跃设备会话列表",
        responses=api_responses(SessionListEnvelopeSerializer, 401),
    )
    def get(self, request):
        current_sid = request.auth.get("sid") if isinstance(request.auth, dict) else None
        sessions = TokenService.list_user_sessions(request.user, current_sid=current_sid)
        return self.success(sessions, message="查询成功")


class SessionDetailView(StandardAPIView):
    """踢出当前账号的指定设备会话。URL: DELETE /auth/sessions/<sid>/"""

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "token_refresh"

    @extend_schema(
        tags=["account"],
        summary="踢出指定设备会话",
        responses=api_responses(EmptyEnvelopeSerializer, 401, 404, 429),
    )
    def delete(self, request, sid):
        existed = TokenService.revoke_session(request.user, sid)
        if not existed:
            return self.error(
                "会话不存在或已失效", status_code=404, error_code=ErrorCode.AUTH_SESSION_NOT_FOUND
            )
        _audit(
            "auth.session.revoke",
            request,
            user_id=request.user.pk,
            username=request.user.username,
            sid=str(sid)[:8],
        )
        return self.success(message="已下线该设备")


class PasswordResetRequestView(StandardAPIView):
    """申请密码重置(仅向账号已绑定的匹配邮箱异步发送一次性重置令牌,防枚举统一返回 200)。"""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password_reset"

    @extend_schema(
        tags=["account"],
        summary="申请密码重置",
        request=PasswordResetRequestSerializer,
        responses=api_responses(EmptyEnvelopeSerializer, 400, 429),
        auth=[],
    )
    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        username = unicodedata.normalize("NFKC", serializer.validated_data["username"])
        submitted_email = serializer.validated_data["email"].strip().lower()

        user = User.objects.filter(username=username, is_delete=False).first()
        # 严格校验账号已绑定邮箱且与请求提交邮箱一致,且仅发往数据库记录的 user.email(防任意邮箱接管)
        bound_email = (user.email or "").strip().lower() if user is not None else ""
        if user is not None and bound_email and bound_email == submitted_email:
            reset_token = create_password_reset_token(user.pk, token_version=user.token_version)
            dispatch_password_reset_email(user.email.strip(), user.username, reset_token)
            _audit(
                "auth.password_reset.requested", request, user_id=user.pk, username=user.username
            )
        else:
            _audit("auth.password_reset.ignored", request, username=username)

        return self.success(message="如果账号与绑定邮箱匹配，重置说明已发送，请注意查收")


class PasswordResetConfirmView(StandardAPIView):
    """使用一次性重置令牌完成密码重置,并吊销该用户所有旧会话。"""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password_reset"

    @extend_schema(
        tags=["account"],
        summary="确认重置密码",
        request=PasswordResetConfirmSerializer,
        responses=api_responses(EmptyEnvelopeSerializer, 400, 429),
        auth=[],
    )
    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        username = unicodedata.normalize("NFKC", serializer.validated_data["username"])
        reset_token = serializer.validated_data["reset_token"]

        if is_account_locked(username, scope="password_reset"):
            _audit("auth.password_reset.locked", request, username=username)
            return self.error(
                "密码重置失败次数过多，请稍后再试",
                status_code=429,
                error_code=ErrorCode.AUTH_RESET_LOCKED,
            )

        class _InvalidResetToken(Exception):
            pass

        try:
            with transaction.atomic():
                user = (
                    User.objects.select_for_update()
                    .filter(username=username, is_delete=False)
                    .first()
                )
                if user is None:
                    raise _InvalidResetToken
                user.set_password(serializer.validated_data["new_password1"])
                user.updated_by = user.pk
                user.save(update_fields=["password", "updated_by", "updated_time"])
                # 在数据库写入成功后才原子消费令牌:DB 失败不丢令牌,令牌不匹配则回滚整个改密事务
                if not consume_password_reset_token(
                    user.pk, reset_token, token_version=user.token_version
                ):
                    raise _InvalidResetToken
                TokenService.revoke_user_tokens(user)
        except _InvalidResetToken:
            locked = record_login_failure(username, scope="password_reset")
            _audit("auth.password_reset.failed", request, username=username, locked=locked)
            return self.error(
                "重置令牌无效或已过期",
                status_code=400,
                error_code=ErrorCode.AUTH_RESET_TOKEN_INVALID,
            )

        clear_login_failures(user.username)
        clear_login_failures(user.username, scope="password_reset")
        _audit("auth.password_reset.success", request, user_id=user.pk, username=user.username)
        return self.success(message="密码重置成功，请使用新密码登录")

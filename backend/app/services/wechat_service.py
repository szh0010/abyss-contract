"""
微信小程序登录服务

流程：
  小程序 wx.login() 拿到临时 code（5 分钟有效、一次性）
    → 后端用 code + AppID + Secret 调 jscode2session 换 openid / unionid
    → 按 openid 查 users：存在则复用，不存在则新建
    → 签发现有 JWT（复用 auth_service.create_access_token）

注意：
  - AppSecret 只保存在后端 .env，绝不下发到小程序前端
  - 个人主体拿不到微信头像/昵称，首登昵称由小程序端后续补填
"""
import uuid
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.user import User
from app.services.auth_service import create_access_token


class WechatLoginError(RuntimeError):
    """微信登录失败的统一异常，携带可对外的提示。"""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code


def _default_nickname(openid: str) -> str:
    """生成兜底昵称；小程序首登后可再由用户修改。"""
    return "守护者" + openid[-4:]


async def code_to_openid(code: str) -> dict:
    """调用微信 jscode2session，返回 { openid, unionid, session_key }。"""
    if not settings.WX_APPID or not settings.WX_SECRET:
        raise WechatLoginError("微信登录未配置 AppID / Secret", code=500)

    params = {
        "appid": settings.WX_APPID,
        "secret": settings.WX_SECRET,
        "js_code": code,
        "grant_type": "authorization_code",
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as http:
            resp = await http.get(settings.WX_CODE2SESSION_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as e:
        raise WechatLoginError("微信服务暂时不可用，请稍后重试", code=502) from e

    # 微信业务错误：{ errcode, errmsg }
    if data.get("errcode"):
        errcode = data.get("errcode")
        errmsg = data.get("errmsg", "微信登录失败")
        # code 无效/过期/被使用过
        if errcode in (40029, 40163, 40013):
            raise WechatLoginError("登录凭证已失效，请重新登录", code=401)
        raise WechatLoginError(f"微信登录失败：{errmsg}", code=502)

    openid = data.get("openid")
    if not openid:
        raise WechatLoginError("微信未返回 openid，请重试", code=502)

    return {
        "openid": openid,
        "unionid": data.get("unionid"),
        "session_key": data.get("session_key"),
    }


async def login_by_wechat(
    db: AsyncSession,
    code: str,
    nick_name: Optional[str] = None,
) -> tuple[User, str, bool]:
    """
    微信一键登录主入口。

    返回: (user, access_token, is_new)
      is_new=True 表示本次新建账号，前端应引导补填昵称
    """
    identity = await code_to_openid(code)
    openid = identity["openid"]
    unionid = identity.get("unionid")

    # 1. 按 openid 查号
    result = await db.execute(select(User).where(User.openid == openid))
    user = result.scalar_one_or_none()

    is_new = False
    if user is None:
        # 2. 新账号：用户名用 openid 派生，避免与网站用户名冲突
        base_name = (nick_name or _default_nickname(openid)).strip()[:50]
        username = base_name or _default_nickname(openid)

        # 重名兜底：追加短随机串
        exists = await db.execute(select(User.id).where(User.username == username))
        if exists.scalar_one_or_none():
            username = f"{base_name}_{uuid.uuid4().hex[:6]}"

        user = User(
            username=username,
            # 微信账号无密码占位哈希；登录走 openid，不走密码校验
            hashed_password="",
            openid=openid,
            unionid=unionid,
        )
        db.add(user)
        await db.flush()
        await db.refresh(user)
        is_new = True
    else:
        # 老微信账号：补写可能更新的 unionid
        if unionid and user.unionid != unionid:
            user.unionid = unionid

    token = create_access_token(subject=user.username)
    return user, token, is_new

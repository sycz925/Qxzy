#!/usr/bin/env python3
# 照搬上游 YuQuant 工作区（2026-12-20 新增）app/server/services/legulegu_service.py。
# 桌面适配：app.server.repositories.get_system_config_repo → calendar_repos（SQLite）；
#            app.server.config.get_settings().LEGULEGU_TOKEN → 进程环境变量 LEGULEGU_TOKEN。
"""乐咕乐股（legulegu.com）Token 配置与校验服务

- 设置页保存的 token 存 system_config.legulegu_token，优先级高于 .env 的 LEGULEGU_TOKEN
- Token 用于更新指数 PE_TTM（指数基础 PE / 市场平均 PE）
- 乐咕乐股 token 按天有效，过期后接口返回 401 invalid_token
"""
import hashlib
import logging
from datetime import datetime
from typing import Any, Dict, Optional

import requests

logger = logging.getLogger(__name__)

TOKEN_CONFIG_KEY = 'legulegu_token'
BASE_URL = 'https://legulegu.com'
_USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
               '(KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36')
_VALIDATE_INDEX = '000300.SH'


def _stored_token() -> str:
    """读取设置页保存的 token（system_config）"""
    try:
        from calendar_repos import get_system_config_repo
        val = get_system_config_repo().get_config(TOKEN_CONFIG_KEY, '')
        return val.strip() if isinstance(val, str) else ''
    except Exception as e:  # noqa: BLE001
        logger.warning(f'[LEGULEGU] 读取 token 配置失败: {e}')
        return ''


def _env_token() -> str:
    try:
        # 桌面适配：上游 get_settings().LEGULEGU_TOKEN 来自 .env / 环境变量；
        # 桌面无 pydantic Settings，直接读进程环境变量（名称与上游一致）。
        import os
        return (os.environ.get('LEGULEGU_TOKEN') or '').strip()
    except Exception:  # noqa: BLE001
        return ''


def derive_daily_token(on_date=None) -> str:
    """乐咕乐股接口 token = 当天日期（YYYY-MM-DD）的 md5（与 akshare 内部算法一致）"""
    d = on_date or datetime.now().date()
    if isinstance(d, str):
        return hashlib.md5(d.encode()).hexdigest()
    return hashlib.md5(d.isoformat().encode()).hexdigest()


def get_legulegu_token() -> str:
    """优先设置页配置，其次 .env 的 LEGULEGU_TOKEN，都未配置则用当天自动 Token"""
    stored = _stored_token()
    if stored:
        return stored
    env = _env_token()
    if env:
        return env
    return derive_daily_token()


def mask_token(token: str) -> str:
    """只展示首尾若干位，避免接口/界面泄露完整 token"""
    if not token:
        return ''
    if len(token) <= 8:
        return '•' * len(token)
    return f'{token[:4]}••••{token[-4:]}'


def get_legulegu_token_status() -> Dict[str, Any]:
    """前端展示用配置状态（不含完整 token）"""
    stored = _stored_token()
    env = _env_token()
    if stored:
        source, token = 'config', stored
    elif env:
        source, token = 'env', env
    else:
        source, token = 'auto', derive_daily_token()
    return {
        'configured': source in ('config', 'env'),
        'source': source,
        'token_masked': mask_token(token),
    }


def set_legulegu_token(token: Optional[str]) -> Dict[str, Any]:
    """保存 token；传空串表示清除设置页配置（回退到 .env）"""
    from calendar_repos import get_system_config_repo
    repo = get_system_config_repo()
    cleaned = (token or '').strip()
    if cleaned:
        repo.set_config(TOKEN_CONFIG_KEY, cleaned)
    else:
        repo.delete_config(TOKEN_CONFIG_KEY)
    return get_legulegu_token_status()


def create_legulegu_session(timeout: int = 15) -> requests.Session:
    """创建带 UA / CSRF 的 legulegu 会话（CSRF 当前不是必需，取不到不阻塞）"""
    session = requests.Session()
    session.headers.update({'User-Agent': _USER_AGENT})
    try:
        from bs4 import BeautifulSoup
        r0 = session.get(f'{BASE_URL}/stockdata/shanghaiPE', timeout=timeout)
        soup = BeautifulSoup(r0.text, 'html.parser')
        meta = (soup.find('meta', attrs={'name': '_csrf'})
                or soup.find('meta', attrs={'name': 'csrf-token'}))
        if meta and meta.attrs.get('content'):
            session.headers['X-CSRF-Token'] = meta.attrs['content']
    except Exception as e:  # noqa: BLE001
        logger.warning(f'[LEGULEGU] 获取 CSRF 失败: {e}')
    return session


def validate_legulegu_token(token: Optional[str] = None, timeout: int = 15) -> Dict[str, Any]:
    """调用乐咕乐股接口验证 token 是否有效（用沪深300 指数 PE 接口做探测）"""
    tok = (token or '').strip() or get_legulegu_token()
    if not tok:
        return {'success': False, 'valid': False, 'message': '请先填写 Token'}

    try:
        session = create_legulegu_session(timeout=timeout)
        resp = session.get(
            f'{BASE_URL}/api/stockdata/index-basic-pe',
            params={'indexCode': _VALIDATE_INDEX, 'token': tok},
            timeout=timeout,
        )
    except Exception as e:  # noqa: BLE001
        return {'success': False, 'valid': False,
                'message': f'请求乐咕乐股失败：{str(e)[:120]}'}

    if resp.status_code == 401:
        msg = 'Token 无效或已过期'
        try:
            msg = resp.json().get('message') or msg
        except Exception:  # noqa: BLE001
            pass
        return {'success': False, 'valid': False, 'message': msg}

    if resp.status_code != 200:
        return {'success': False, 'valid': False,
                'message': f'验证请求失败（HTTP {resp.status_code}）'}

    try:
        payload = resp.json()
    except Exception:  # noqa: BLE001
        return {'success': False, 'valid': False, 'message': '乐咕乐股返回内容无法解析'}

    rows = payload.get('data') if isinstance(payload, dict) else None
    if not rows:
        return {'success': False, 'valid': False, 'message': 'Token 校验未通过：接口未返回数据'}

    last = rows[-1] if isinstance(rows[-1], dict) else {}
    pe = last.get('addTtmPe')
    date = last.get('date')
    return {'success': True, 'valid': True,
            'message': f'Token 有效（沪深300 PE_TTM {pe}，{date}）'}

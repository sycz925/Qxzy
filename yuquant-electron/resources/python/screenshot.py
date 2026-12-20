"""
截图压缩服务 —— 照搬上游 app/server/api/screenshot.py（tag 1.0.0 @ 4625565）
桌面端无 HTTP 服务器，把 StreamingResponse 改为 JSON-RPC 返回 base64 与大小信息。
业务逻辑（RGB 转换、质检循环、缩尺寸循环）逐行保持上游一致。
"""
import base64
import io
import logging
from typing import Optional

logger = logging.getLogger(__name__)


def compress_screenshot(image_data: str, max_size_kb: int = 500, quality: int = 85) -> dict:
    """压缩截图到指定大小（上游 compress_screenshot 的 JSON-RPC 适配）"""
    try:
        from PIL import Image

        # 解码 base64
        if ',' in image_data:
            image_data = image_data.split(',', 1)[1]

        image_bytes = base64.b64decode(image_data)
        img = Image.open(io.BytesIO(image_bytes))

        # 转为RGB（去掉alpha通道，JPEG不支持）
        if img.mode in ('RGBA', 'P'):
            background = Image.new('RGB', img.size, (255, 255, 255))
            if img.mode == 'P':
                img = img.convert('RGBA')
            background.paste(img, mask=img.split()[3] if len(img.split()) == 4 else None)
            img = background
        elif img.mode != 'RGB':
            img = img.convert('RGB')

        # 逐步降低质量直到达到目标大小
        max_bytes = max_size_kb * 1024
        output = io.BytesIO()

        while quality > 10:
            output.seek(0)
            output.truncate()
            img.save(output, format='JPEG', quality=quality, optimize=True)
            size = output.tell()
            if size <= max_bytes:
                break
            quality -= 5

        # 如果质量降到最低还是太大，缩小尺寸
        if output.tell() > max_bytes:
            while output.tell() > max_bytes and img.size[0] > 800:
                new_width = int(img.size[0] * 0.8)
                new_height = int(img.size[1] * 0.8)
                img = img.resize((new_width, new_height), Image.LANCZOS)
                output.seek(0)
                output.truncate()
                img.save(output, format='JPEG', quality=quality, optimize=True)

        output.seek(0)
        data = output.read()
        size_kb = round(len(data) / 1024)
        logger.info(f"[截图压缩] 原始{len(image_bytes)//1024}KB → 压缩后{size_kb}KB (质量{quality})")

        return {
            'success': True,
            'image_base64': base64.b64encode(data).decode('ascii'),
            'size_kb': size_kb,
            'original_kb': len(image_bytes) // 1024,
            'quality': quality,
            'filename': f"screenshot_{size_kb}kb.jpg",
        }
    except Exception as e:
        logger.error(f"截图压缩失败: {e}")
        raise ValueError(f"压缩失败: {str(e)}")


def rpc_compress(params: Optional[dict] = None) -> dict:
    """JSON-RPC 入口：screenshot:compress {image_data, max_size_kb?, quality?}"""
    p = params or {}
    return compress_screenshot(
        image_data=p.get('image_data', '') or '',
        max_size_kb=int(p.get('max_size_kb', 500) or 500),
        quality=int(p.get('quality', 85) or 85),
    )

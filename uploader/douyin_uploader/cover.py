"""Set a Douyin video cover without accepting unrelated dialogs."""

import asyncio
import re
from pathlib import Path

from patchright.async_api import Locator, Page


# Compare a small RGB thumbnail, allowing for cropping, JPEG compression and resizing.
_SIZE = 20
_MAX_MEAN_ERROR = 16
_READ_PIXELS = """(images, size) => {
    const result = [];
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = size;
    const ctx = canvas.getContext('2d', {willReadFrequently: true});
    ctx.imageSmoothingQuality = 'high';
    for (const image of images) {
        if (image.tagName === 'IMG' && (!image.complete || !image.naturalWidth)) continue;
        try {
            ctx.clearRect(0, 0, size, size);
            ctx.drawImage(image, 0, 0, size, size);
            result.push(Array.from(ctx.getImageData(0, 0, size, size).data));
        } catch (error) {
            if (error.name !== 'SecurityError') throw error;
            // A cross-origin image without pixel access cannot prove the cover was set.
        }
    }
    return result;
}"""


def _reference(path: str, portrait: bool):
    import cv2
    import numpy as np

    image = cv2.imdecode(np.frombuffer(Path(path).read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("封面图片无法解码")
    height, width = image.shape[:2]
    ratio = 3 / 4 if portrait else 4 / 3
    w, h = min(width, max(1, round(height * ratio))), min(height, max(1, round(width / ratio)))
    x, y = (width - w) // 2, (height - h) // 2
    crop = image[y:y + h, x:x + w]
    rgb = cv2.resize(crop, (_SIZE, _SIZE), interpolation=cv2.INTER_AREA)[:, :, ::-1]
    return rgb.reshape(-1, 3).astype(np.int16)


async def _verify_image(images: Locator, expected, stage: str, timeout: float = 20) -> None:
    import numpy as np

    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        samples = await images.evaluate_all(_READ_PIXELS, _SIZE)
        if len(samples) == 1:
            actual = np.asarray(samples[0], dtype=np.int16).reshape(-1, 4)[:, :3]
            if np.abs(actual - expected).mean() <= _MAX_MEAN_ERROR:
                return
        if asyncio.get_running_loop().time() >= deadline:
            raise RuntimeError(f"{stage}未匹配指定封面，已停止提交")
        await asyncio.sleep(0.35)


def _slot(page: Page, label: str) -> Locator:
    control = page.locator('[class*="coverControl-"]:visible').filter(has_text=label)
    return control.locator('[class^="cover-"]').filter(has=page.locator("img"))


async def _finish_editor(page: Page, editor: Locator, *, portrait_only: bool, timeout: float = 25) -> None:
    button = editor.get_by_role("button", name="完成", exact=True)
    await button.click(timeout=15000)
    # Only a portrait-only request may decline Douyin's optional landscape suggestion.
    suggestion = page.locator(".dy-creator-content-modal:visible").filter(
        has_text="设置横封面获更多流量",
        has=page.get_by_role("button", name="设置横封面", exact=True),
    )
    dialogs = page.locator(".dy-creator-content-modal:visible, .semi-modal-content:visible")
    deadline = asyncio.get_running_loop().time() + timeout
    declined = False
    while await dialogs.count():
        if await suggestion.count():
            if not portrait_only:
                raise RuntimeError("平台提示横封面未设置，已停止提交")
            if not declined:
                await suggestion.get_by_role("button", name="暂不设置", exact=True).click(timeout=5000)
                declined = True
        if asyncio.get_running_loop().time() >= deadline:
            raise RuntimeError("封面弹窗未关闭，已停止提交")
        await asyncio.sleep(0.25)


async def set_video_cover(page: Page, portrait: str | None, landscape: str | None) -> None:
    covers = {
        label: (path, _reference(path, label == "竖封面"))
        for label, path in (("竖封面", portrait), ("横封面", landscape)) if path
    }
    if not covers:
        return

    area = _slot(page, next(iter(covers)))
    await area.hover(timeout=12000)
    trigger = area.get_by_text(re.compile(r"^(选择|编辑|设置)封面$"))
    await trigger.wait_for(state="visible", timeout=5000)
    await trigger.evaluate("element => element.click()")
    editor = page.locator(".dy-creator-content-modal:visible").filter(
        has=page.get_by_text("上传封面", exact=True)
    )
    await editor.wait_for(state="visible", timeout=10000)
    for label, (path, expected) in covers.items():
        preview = editor.get_by_text(re.compile(f"^{label}预览"))
        if not await preview.count():
            await editor.get_by_text("设置" + label, exact=True).first.click(timeout=5000)
        await preview.first.wait_for(state="visible", timeout=6000)
        # The AI reference image lives in another .semi-upload. Never guess by input order.
        upload = editor.locator(
            ".semi-upload:has(.semi-upload-drag-area-main-text) input.semi-upload-hidden-input"
        )
        await upload.wait_for(state="attached", timeout=5000)
        await upload.set_input_files(path, timeout=10000)
        thumbnail = editor.locator('canvas.lower-canvas:visible:not([class*="cloudImage-"])')
        await _verify_image(thumbnail, expected, "编辑器" + label)
    await _finish_editor(page, editor, portrait_only=not landscape)
    for label, (_, expected) in covers.items():
        await _verify_image(_slot(page, label).locator("img:visible"), expected, "创作页" + label)

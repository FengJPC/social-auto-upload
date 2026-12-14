"""Local-only fixtures for the video cover editor. No cookies or creator site required."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from patchright.async_api import async_playwright

from uploader.douyin_uploader import cover
from uploader.douyin_uploader.main import DouYinVideo, _launch_options


class NoCoverTests(unittest.IsolatedAsyncioTestCase):
    async def test_unspecified_cover_does_not_touch_page(self):
        await cover.set_video_cover(None, None, None)


_EDITOR = """
<div class="coverControl-test">
  <div class="cover-test"><img width="90" height="120"><span>选择封面</span></div>
  <div class="cover-tip-test"></div><div>竖封面3:4</div>
</div>
<div hidden class="dy-creator-content-modal"><button>暂不设置</button></div>
<div id="editor" hidden class="dy-creator-content-modal">
  <div class="semi-upload"><input class="semi-upload-hidden-input" type="file" id="ai"></div>
  <div class="semi-upload">
    <span>上传封面</span>
    <div class="semi-upload-drag-area-main-text">拖拽文件</div>
    <input class="semi-upload-hidden-input" type="file" id="custom">
    <input class="semi-upload-hidden-input-replace" type="file" id="replace">
  </div>
  <div>竖封面预览（3:4）</div>
  <canvas class="lower-canvas cloudImage-demo"></canvas>
  <canvas class="lower-canvas" id="preview" width="60" height="80"></canvas>
  <button id="done">完成</button>
</div>
<div hidden id="suggestion" class="dy-creator-content-modal">
  <div id="prompt">设置横封面获更多流量</div>
  <button id="decline">暂不设置</button><button>设置横封面</button>
</div>
<button>确定</button><button>发布</button>
<script>
 window.calls = [];
 document.addEventListener('click', e => {
   if (e.target.tagName === 'BUTTON') calls.push(e.target.innerText);
 });
 const el = id => document.getElementById(id);
 document.querySelector('.cover-test').onclick = () => el('editor').hidden = false;
 el('custom').onchange = async e => {
   const bitmap = await createImageBitmap(e.target.files[0]);
   setTimeout(() => el('preview').getContext('2d').drawImage(bitmap, 0, 0, 60, 80), 60);
 };
 el('done').onclick = () => setTimeout(() => el('suggestion').hidden = false, 120);
 el('decline').onclick = () => {
   el('editor').hidden = el('suggestion').hidden = true;
   if (!window.keepOldImage)
       document.querySelector('.cover-test img').src = el('preview').toDataURL();
 };
</script>
"""


@unittest.skipUnless(os.environ.get("SAU_TEST_CHROME"), "set SAU_TEST_CHROME for offline DOM tests")
class CoverEditorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import cv2
        import numpy as np

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "portrait.png"
        image = np.full((80, 60, 3), (215, 100, 70), np.uint8)
        image[:40] = (10, 30, 190)
        self.file.write_bytes(cv2.imencode(".png", image)[1].tobytes())
        runtime = await async_playwright().start()
        self.addAsyncCleanup(runtime.stop)
        opts = _launch_options(True)
        opts.pop("channel", None)
        opts["executable_path"] = os.environ["SAU_TEST_CHROME"]
        browser = await runtime.chromium.launch(**opts)
        self.addAsyncCleanup(browser.close)
        self.page = await browser.new_page(offline=True)
        await self.page.set_content(_EDITOR)
        self.editor = self.page.locator("#editor")
        self.video = DouYinVideo(
            "demo", "demo.mp4", [], 0, "unused.json", thumbnail_portrait_path=str(self.file)
        )

    async def fixture(self, expression):
        # The event log and flags live in the offline fixture's own JS world.
        return await self.page.evaluate(expression, isolated_context=False)

    async def test_declines_only_landscape_offer_and_verifies_preview(self):
        await self.video.set_thumbnail(self.page)
        self.assertEqual(await self.fixture("calls"), ["完成", "暂不设置"])
        self.assertEqual(await self.fixture(
            "Array.from(document.querySelectorAll('input'), i => i.files.length)"
        ), [0, 1, 0])
        self.assertFalse(await self.editor.is_visible())

    async def test_direct_close_requires_no_second_click(self):
        await self.fixture("() => { el('done').onclick = el('decline').onclick; }")
        await self.video.set_thumbnail(self.page)
        self.assertEqual(await self.fixture("calls"), ["完成"])

    async def test_do_not_skip_requested_landscape(self):
        await self.fixture("el('editor').hidden = false")
        with self.assertRaisesRegex(RuntimeError, "横封面未设置"):
            await cover._finish_editor(self.page, self.editor, portrait_only=False, timeout=2)
        self.assertEqual(await self.fixture("calls"), ["完成"])

    async def test_do_not_accept_unknown_dialog(self):
        await self.fixture("el('editor').hidden = false; el('prompt').innerText = '其他设置'")
        with self.assertRaisesRegex(RuntimeError, "弹窗未关闭"):
            await cover._finish_editor(self.page, self.editor, portrait_only=True, timeout=0.5)
        self.assertEqual(await self.fixture("calls"), ["完成"])

    async def test_editor_close_alone_is_not_success(self):
        await self.fixture("window.keepOldImage = true")
        original = cover._verify_image

        async def short_wait(images, expected, stage):
            await original(images, expected, stage, timeout=1.2)

        with patch.object(cover, "_verify_image", short_wait):
            with self.assertRaisesRegex(RuntimeError, "创作页竖封面未匹配"):
                await self.video.set_thumbnail(self.page)
        self.assertEqual(await self.fixture("calls"), ["完成", "暂不设置"])

    async def test_wrong_image_is_rejected(self):
        await self.fixture("""() => {
            el('editor').hidden = false;
            const ctx = el('preview').getContext('2d');
            ctx.fillStyle = 'lime';
            ctx.fillRect(0, 0, 60, 80);
        }""")
        reference = cover._reference(str(self.file), True)
        with self.assertRaisesRegex(RuntimeError, "未匹配"):
            await cover._verify_image(self.page.locator("#preview"), reference, "编辑器", timeout=0)
        self.assertEqual(await self.fixture("calls"), [])

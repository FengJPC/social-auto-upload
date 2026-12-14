"""Optional offline integration tests against a local Chrome, never a real account."""
import os
import unittest
from datetime import datetime
from patchright.async_api import async_playwright
from uploader.douyin_uploader.main import DouYinVideo, _launch_options


@unittest.skipUnless(os.environ.get("SAU_TEST_CHROME"), "set SAU_TEST_CHROME to run local DOM tests")
class CreatorPageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        playwright = await async_playwright().start()
        self.addAsyncCleanup(playwright.stop)
        opts = _launch_options(True)
        opts.pop("channel", None)
        opts["executable_path"] = os.environ["SAU_TEST_CHROME"]
        browser = await playwright.chromium.launch(**opts)
        self.addAsyncCleanup(browser.close)
        self.page = await browser.new_page(offline=True)
        self.video = DouYinVideo("demo", "demo.mp4", [], 0, "unused.json")

    async def test_success_with_hidden_failure(self):
        await self.page.set_content("""
          <div class="progress-div"><div hidden>上传失败</div></div>
          <button>重新上传</button>
        """)
        await self.video.wait_for_video_upload(self.page, timeout=0)

    async def test_old_card_success(self):
        await self.page.set_content('<div class="long-card-a"><div>已完成 重新上传</div></div>')
        await self.video.wait_for_video_upload(self.page, timeout=0)

    async def test_visible_failure_has_priority(self):
        await self.page.set_content("""
          <div class="progress-div"><div hidden>上传失败</div><div>上传失败</div></div>
          <button>重新上传</button>
        """)
        with self.assertRaisesRegex(RuntimeError, "上传失败"):
            await self.video.wait_for_video_upload(self.page, timeout=0)

    async def test_hidden_legacy_success_is_ignored(self):
        await self.page.set_content('<div class="long-card-a" hidden><div>重新上传</div></div>')
        with self.assertRaises(TimeoutError):
            await self.video.wait_for_video_upload(self.page, timeout=0)

    async def test_schedule_readback(self):
        await self.page.set_content("""
          <label class="radio-1">定时发布</label>
          <input class="semi-input" placeholder="日期和时间">
        """)
        await self.video.set_schedule_time_douyin(self.page, datetime(2030, 10, 11, 20))
        self.assertEqual(await self.page.locator('input').input_value(), '2030-10-11 20:00')

    async def test_file_parser_and_submit_offline(self):
        # All routes are handled locally and the context is offline.
        paths = []
        async def fixture(route):
            url = route.request.url
            paths.append(url)
            if url.endswith("/upload"):
                html = """<input type="file" accept="video/*">
                <script>
                  document.querySelector("input").onchange = async event => {
                    const code = 'onmessage=e=>postMessage(e.data.size)';
                    const worker = new Worker(URL.createObjectURL(new Blob([code])));
                    worker.onmessage = e => {
                      if (e.data > 0) location.href = '/creator-micro/content/post/video?test=1';
                    };
                    worker.postMessage(event.target.files[0]);
                  };
                </script>"""
            elif "/post/video" in url:
                html = """<input placeholder="填写作品标题">
                  <div contenteditable="true" class="zone-container"></div>
                  <button>重新上传</button>
                  <a role="button" href="/creator-micro/content/manage">发布</a>"""
            else:
                html = "<p>done</p>"
            await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
        await self.page.route("**/*", fixture)
        self.video.file_path = {"name": "demo.mp4", "mimeType": "video/mp4", "buffer": b"fixture"}
        self.video.desc = "离线模拟"
        await self.video._prepare_video(self.page)
        self.assertEqual(await self.page.locator("input").input_value(), "demo")
        self.assertEqual(await self.page.locator(".zone-container").inner_text(), "离线模拟")
        await self.video.submit_video_once(self.page)
        self.assertEqual(sum(u.endswith("/manage") for u in paths), 1)

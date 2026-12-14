"""Offline regressions. No tests contact a creator account."""
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock
from sau_commands.bilibili import bilibili_timestamp
from uploader.douyin_uploader.main import DouYinVideo


class SubmissionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.video = DouYinVideo("demo", "clip.mp4", [], 0, "account.json")
        self.page = MagicMock()
        self.page.locator.return_value.count = AsyncMock(return_value=0)
        self.button = self.page.get_by_role.return_value
        self.button.wait_for = AsyncMock()
        self.button.click = AsyncMock()
        self.page.wait_for_url = AsyncMock()

    def test_bilibili_beijing_time(self):
        utc = datetime(2030, 12, 1, 12, tzinfo=timezone.utc)
        local = datetime(2030, 12, 1, 20)
        self.assertEqual(bilibili_timestamp(local), int(utc.timestamp()))
        self.assertEqual(bilibili_timestamp(utc), int(utc.timestamp()))

    async def test_click_timeout_is_not_retried(self):
        self.page.wait_for_url.side_effect = TimeoutError()
        with self.assertRaisesRegex(RuntimeError, "待核对"):
            await self.video.submit_video_once(self.page)
        self.button.click.assert_awaited_once()

    async def test_never_click_when_verification_required(self):
        self.page.locator.return_value.count.return_value = 1
        with self.assertRaisesRegex(RuntimeError, "验证"):
            await self.video.submit_video_once(self.page)
        self.button.click.assert_not_awaited()

    async def test_schedule_mismatch_never_clicks(self):
        self.video.publish_strategy = "scheduled"
        self.video.publish_date = datetime.now() + timedelta(days=1)
        self.video.set_schedule_time_douyin = AsyncMock(side_effect=RuntimeError("回读不一致"))
        with self.assertRaisesRegex(RuntimeError, "回读"):
            await self.video.submit_video_once(self.page)
        self.button.click.assert_not_awaited()

    async def test_upload_wait_is_bounded(self):
        self.page.locator.return_value.get_by_text.return_value.filter.return_value.count = AsyncMock(return_value=0)
        self.page.get_by_text.return_value.filter.return_value.count = AsyncMock(return_value=0)
        with self.assertRaises(TimeoutError):
            await self.video.wait_for_video_upload(self.page, timeout=0)

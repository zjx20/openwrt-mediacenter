import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from mediacenter.api import routes
from mediacenter.main import MediaCenter


class StopVolumeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.previous = routes._mc
        self.mc = MediaCenter()
        self.mc.background_player = AsyncMock()
        routes.init_api(self.mc)
        p = patch("mediacenter.audio.pulse.set_sink_volume", new_callable=AsyncMock)
        self.volume = p.start()
        self.addCleanup(p.stop)
        self.addCleanup(routes.init_api, self.previous)
        self.addAsyncCleanup(self.mc.stop_timer.shutdown)

    async def schedule(self, **values):
        return await routes.set_stop_timer(routes.StopTimerRequest(**values))

    async def test_restore_only_after_stop(self):
        started, release = asyncio.Event(), asyncio.Event()
        async def stop():
            started.set()
            await release.wait()
        self.mc.background_player.stop.side_effect = stop
        status = await self.schedule(duration=0.01, system_volume_on_stop=50)
        self.assertEqual(status["system_volume_on_stop"], 50)
        await asyncio.wait_for(started.wait(), 1)
        self.volume.assert_not_awaited()
        release.set()
        await self.mc.stop_timer.shutdown()
        self.volume.assert_awaited_once_with(volume=50, sink=None)
        self.assertIsNone((await routes.get_stop_timer())["system_volume_on_stop"])

    async def test_cancel(self):
        await self.schedule(duration=0.015, system_volume_on_stop=50)
        await routes.cancel_stop_timer()
        await asyncio.sleep(0.04)
        self.volume.assert_not_awaited()
        self.mc.background_player.stop.assert_not_awaited()

    async def test_replace(self):
        await self.schedule(duration=0.025, system_volume_on_stop=50)
        await self.schedule(duration=0.01, system_volume_on_stop=0)
        await asyncio.sleep(0.05)
        self.volume.assert_awaited_once_with(volume=0, sink=None)
        self.mc.background_player.stop.assert_awaited_once()

    async def test_plain_timer(self):
        await self.schedule(duration=0.025, system_volume_on_stop=50)
        await self.schedule(duration=0.01)
        await asyncio.sleep(0.05)
        self.volume.assert_not_awaited()
        self.mc.background_player.stop.assert_awaited_once()

    async def test_invalid_volume_keeps_previous_timer(self):
        await self.schedule(duration=1800, system_volume_on_stop=50)
        for value in [-1, 151, 2.1, True, "50"]:
            with self.assertRaises(ValidationError):
                await self.schedule(duration=1, system_volume_on_stop=value)
        self.assertEqual((await routes.get_stop_timer())["system_volume_on_stop"], 50)

    async def test_error_reported(self):
        self.volume.side_effect = RuntimeError("volume failed")
        with self.assertLogs("mediacenter.stop_timer", level="ERROR"):
            await self.schedule(duration=0.01, system_volume_on_stop=50)
            await asyncio.sleep(0.05)
        self.assertEqual((await routes.get_stop_timer())["last_error"], "volume failed")

    async def test_stop_failure_still_restores_volume(self):
        self.mc.background_player.stop.side_effect = RuntimeError("stop failed")
        with self.assertLogs("mediacenter.stop_timer", level="ERROR"):
            await self.schedule(duration=0.01, system_volume_on_stop=50)
            await asyncio.sleep(0.05)
        self.volume.assert_awaited_once_with(volume=50, sink=None)
        self.assertIn("stop failed", (await routes.get_stop_timer())["last_error"])

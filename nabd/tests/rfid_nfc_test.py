import asyncio
import unittest.mock
from unittest import TestCase

import nfcdev  # type: ignore

from nabd.rfid import TagTechnology
from nabd.rfid_nfc_dev import (
    RfidNFCDev,
    RfidNFCDevDetectTagRemoval,
    RfidNFCDevDiscoverTags,
)


class FakeFSM:
    """Records what RfidNFCDev asks of pynfcdev's state machine."""

    def __init__(self, loop):
        self.loop = loop
        self.state = None
        self.messages = []

    def get_device_state(self):
        return nfcdev.NFCDeviceState.SELECTED

    def set_state(self, state):
        self.state = state

    def write_message(self, message):
        self.messages.append(message)


class TestRfidNFCDevWrite(TestCase):
    """
    After a tag is written, the reader must wait for its removal: discovering
    tags again reported the written tag as a new one, and services ran its
    new action right after the write (upstream #389).
    """

    UID = b"\xD0\x02\x1A\x05\x3B\x47\x2C\x74"

    def setUp(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        with unittest.mock.patch("os.path.exists", return_value=False):
            self.dev = RfidNFCDev()
        self.fsm = FakeFSM(self.loop)
        self.dev._RfidNFCDev__fsm = self.fsm
        self.tag_info = unittest.mock.Mock()
        self.tag_info.tag_id.return_value = bytes(reversed(self.UID))

    def tearDown(self):
        self.loop.close()
        asyncio.set_event_loop(None)

    def _write(self):
        return asyncio.ensure_future(
            self.dev.write(TagTechnology.ST25TB, self.UID, 26, 7, None)
        )

    async def _write_tag(self, succeed):
        write = self._write()
        await asyncio.sleep(0)
        # The reader selected the tag, then wrote its blocks.
        writing = self.fsm.state.process_selected_tag(
            nfcdev.NFCTagType.ST25TB, self.tag_info
        )
        if succeed:
            self.fsm.set_state(writing.success())
        else:
            self.fsm.set_state(writing.failure())
        return await write

    def test_written_tag_waits_for_removal(self):
        self.assertTrue(self.loop.run_until_complete(self._write_tag(True)))
        self.assertIsInstance(self.fsm.state, RfidNFCDevDetectTagRemoval)

    def test_failed_write_waits_for_removal(self):
        self.assertFalse(self.loop.run_until_complete(self._write_tag(False)))
        self.assertIsInstance(self.fsm.state, RfidNFCDevDetectTagRemoval)

    def test_timeout_discovers_tags_again(self):
        async def write_without_tag():
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(self._write(), timeout=0.01)

        self.loop.run_until_complete(write_without_tag())
        self.assertIsInstance(self.fsm.state, RfidNFCDevDiscoverTags)

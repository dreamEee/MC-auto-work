import time
import unittest
from unittest.mock import MagicMock, patch

from src.char import BaseChar as base_char_mod
from src.char.BaseChar import BaseChar
from src.foreground_driver import ForegroundDriver, was_synthetic_key_sent_recently


class TestCombatFreezeGuards(unittest.TestCase):
    def test_click_liberation_bails_out_when_icon_stays_ready(self):
        task = MagicMock()
        task.use_liberation = True
        task.in_liberation = False
        task.in_team.return_value = (True, 0, 3)
        task.get_liberation_key.return_value = 'r'
        task.next_frame.side_effect = lambda: time.sleep(0.01)

        char = BaseChar(task, 0, char_name='char_linnai')
        char.liberation_available = MagicMock(return_value=True)
        char.send_liberation_key = MagicMock()
        char.alert_skill_failed = MagicMock()

        with patch.object(base_char_mod, 'LIBERATION_STILL_READY_TIME_OUT', 0.15):
            start = time.time()
            result = char.click_liberation(wait_if_cd_ready=0)
            elapsed = time.time() - start

        self.assertFalse(result)
        self.assertLess(elapsed, 1.0)
        self.assertGreaterEqual(char.send_liberation_key.call_count, 1)
        char.alert_skill_failed.assert_not_called()

    def test_foreground_driver_tracks_synthetic_keys_and_releases_mouse(self):
        dispatched = []
        driver = ForegroundDriver(send_input_fn=lambda inp: dispatched.append(inp) or 1)
        driver.ensure_foreground = MagicMock(return_value=True)
        driver.is_cursor_showing = MagicMock(return_value=False)

        driver.key_down(1234, 'f')
        self.assertTrue(driver.was_key_sent_recently('f', window=1.0))
        self.assertTrue(was_synthetic_key_sent_recently('f', window=1.0))
        self.assertFalse(driver.was_key_sent_recently('z', window=1.0))

        driver.mouse_down(1234, button='left')
        self.assertIn('left', driver._held_mouse_buttons)

        driver.release_all_keys()
        self.assertEqual(len(driver._held_keys), 0)
        self.assertEqual(len(driver._held_mouse_buttons), 0)
        # Expect key_down('f'), mouse_down('left'), key_up('f'), mouse_up('left')
        self.assertEqual(len(dispatched), 4)

    def test_cloud_helpers_tolerate_missing_cloud_game_global_config(self):
        from ok import og
        from src import cloud_compat, cloud_input

        class MissingCloudConfig:
            def get_config(self, option):
                raise RuntimeError(f'Can not find global config {option}')

        with patch.object(og, 'global_config', MissingCloudConfig()):
            self.assertFalse(cloud_compat.compat_enabled())
            self.assertFalse(cloud_input._enabled('Hide System Cursor'))

    def test_deferred_ocr_init_is_idempotent_and_skips_ctor_spawn(self):
        import threading
        from ok.task.TaskExecutor import TaskExecutor

        device_manager = MagicMock()
        global_config = MagicMock()
        global_config.get_config.return_value = {}
        exit_event = threading.Event()
        cfg = {'ocr': {'lib': 'onnxocr', 'params': {'use_openvino': True, 'use_npu': True}}}

        with patch.object(TaskExecutor, '_preimport_ocr_modules') as mock_preimport, \
             patch.object(TaskExecutor, '_init_default_ocr') as mock_worker:
            executor = TaskExecutor(
                device_manager,
                exit_event=exit_event,
                global_config=global_config,
                config=cfg,
                defer_ocr_init=True,
            )
            self.assertFalse(executor._ocr_init_started)
            self.assertIsNone(executor._ocr_init_thread)
            mock_preimport.assert_not_called()

            executor.init_default_ocr()
            executor.init_default_ocr()  # idempotent second call
            if executor._ocr_init_thread is not None:
                executor._ocr_init_thread.join(timeout=2)

            self.assertTrue(executor._ocr_init_started)
            mock_preimport.assert_called_once()
            mock_worker.assert_called_once()


if __name__ == '__main__':
    unittest.main()

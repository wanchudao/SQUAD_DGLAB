import copy
import os
import threading
import unittest

from squad_v2.overlay_key_guard import (KEY_NAME_TO_VK, MAX_KEYS,
                                        OverlayKeyGuard, normalize_keys, _WindowsHook)


class FakeHook:
    def __init__(self):
        self.installs = 0
        self.uninstalls = 0
        self.foreground_value = (123, 456)
        self.modifier_value = False
        self.held = set()
        self.ready = threading.Event()
        self.quitting = threading.Event()
        self.preparing = None
        self.release_prepare = None

    def prepare(self):
        self.quitting.clear()
        if self.preparing is not None:
            self.preparing.set()
            if not self.release_prepare.wait(2):
                raise RuntimeError('test prepare timed out')
        return 77

    def foreground(self):
        return self.foreground_value

    def modifiers(self):
        return self.modifier_value

    def held_keys(self):
        return self.held

    def install(self, handler):
        self.installs += 1
        self.handler = handler
        self.ready.set()
        return 99

    def pump(self, stop):
        self.quitting.wait(3)

    def wake(self, tid):
        self.quitting.set()

    def uninstall(self, handle):
        self.uninstalls += 1


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        self.native = FakeHook()
        self.guard = OverlayKeyGuard(_clock=lambda: self.now,
                                     _backend_factory=lambda: self.native)
        self.addCleanup(self.guard.close)
        self.cfg = {'overlay_key_guard': {'enabled': True, 'keys': ['M', 'Tab']},
                    'operation_mode': 'personal'}
        self.state = dict(running=True, desired_running=True, generation=1,
                          source='game', observations=dict(classes=['bleeding'],
                          generation=1, source='game', timestamp=100.))
        self.target = dict(hwnd=123, pid=456)

    def update(self, **kwargs):
        self.guard.update(kwargs.get('cfg', self.cfg), kwargs.get('state', self.state),
                          kwargs.get('target', self.target), kwargs.get('allow', True))

    def start(self):
        self.update()
        self.assertTrue(self.native.ready.wait(1))
        # ready is set inside install, before installed is published.
        with self.guard._control:
            self.assertTrue(self.guard.status()['installed'])

    def event(self, key='M', down=True, flags=0, foreground=None, modifiers=False):
        return self.guard._decide(KEY_NAME_TO_VK.get(key, key), down, flags,
                                  foreground or (123, 456), modifiers, self.now)

    def test_construction_has_no_hook_or_thread(self):
        self.assertIsNone(self.guard._thread)
        self.assertEqual(self.native.installs, 0)
        self.assertEqual(self.guard.status(), dict(installed=False, active=False,
                         reason='按键屏蔽已关闭', error='', blocked_count=0))

    def test_shift_tab_overlay_shortcut_is_passed_through(self):
        self.start()
        self.assertFalse(self.event(160, True))
        self.assertFalse(self.event('Tab', True))
        self.assertFalse(self.event('Tab', False))
        self.assertFalse(self.event(160, False))
        self.assertTrue(self.event('Tab', True))
        self.assertTrue(self.event('Tab', False))

    def test_mapping_and_strict_configuration(self):
        self.assertEqual(KEY_NAME_TO_VK['F12'], 123)
        self.assertEqual(KEY_NAME_TO_VK['PageDown'], 34)
        self.assertNotIn('Esc', KEY_NAME_TO_VK)
        self.assertNotIn('Ctrl', KEY_NAME_TO_VK)
        self.assertEqual(MAX_KEYS, 8)
        self.assertEqual(normalize_keys(['A', '0', 'Tab']), ('A', '0', 'Tab'))
        for bad in (None, 'M', ['m'], ['TAB'], ['Ctrl'], ['M', 'M'],
                    list('ABCDEFGHI'), [True]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_keys(bad)

    def test_valid_bleeding_and_incap_block_both_edges(self):
        self.start()
        self.assertTrue(self.guard.status()['active'])
        self.assertTrue(self.event())
        self.assertTrue(self.event(down=False))
        self.state['observations']['classes'] = ['incap']
        self.update()
        self.assertTrue(self.event('Tab'))
        self.assertTrue(self.event('Tab', False))
        self.assertEqual(self.guard.status()['blocked_count'], 4)
        self.assertFalse(self.event('N'))

    def test_no_keys_and_missing_or_disabled_setting_never_installs(self):
        for setting in ({}, {'enabled': False, 'keys': ['M']},
                        {'enabled': True, 'keys': []}):
            self.update(cfg={'overlay_key_guard': setting})
            self.assertIsNone(self.guard._lease)
            self.assertEqual(self.native.installs, 0)

    def test_invalid_config_fails_open(self):
        for setting in (None, {'enabled': 1, 'keys': ['M']},
                        {'enabled': True, 'keys': ['m']},
                        {'enabled': True, 'keys': ['M', 'M']}):
            self.update(cfg={'overlay_key_guard': setting})
            self.assertIsNone(self.guard._lease)
            self.assertEqual(self.native.installs, 0)

    def test_stale_future_nonfinite_and_missing_frames(self):
        for stamp in (98.999, 100.001, float('nan'), float('inf'), None, True, '100'):
            self.state['observations']['timestamp'] = stamp
            self.update()
            self.assertIsNone(self.guard._lease)
            self.assertEqual(self.native.installs, 0)

    def test_frame_expiry_never_extended_by_repeated_updates(self):
        self.start()
        self.now = 100.9
        self.update()
        self.assertEqual(self.guard._lease.expires, 101.)
        self.now = 101.00001
        self.assertFalse(self.event())
        self.assertFalse(self.guard.status()['active'])
        self.update()
        self.assertIsNone(self.guard._lease)

    def test_pause_stop_allow_false_and_error_release_immediately(self):
        self.start()
        for field, value in (('running', False), ('desired_running', False),
                             ('error', 'capture lost')):
            state = dict(self.state, **{field: value})
            self.update(state=state)
            self.assertIsNone(self.guard._lease)
            self.assertFalse(self.event())
            self.event(down=False)
            self.update()
        self.update(allow=False)
        self.assertFalse(self.event())
        self.assertFalse(self.guard.status()['active'])

    def test_receive_only_never_installs(self):
        self.cfg.update(operation_mode='vehicle', vehicle_role='gunner',
                        gunner_receive_only=True)
        self.update()
        self.assertEqual(self.native.installs, 0)
        self.assertIsNone(self.guard._lease)

    def test_target_validation_and_same_hwnd_pid_required(self):
        for target in (None, {}, dict(hwnd=123, pid=0), dict(hwnd=True, pid=456),
                       dict(hwnd=123, pid='456')):
            self.update(target=target)
            self.assertIsNone(self.guard._lease)
        self.start()
        self.assertFalse(self.event(foreground=(124, 456)))
        self.event(down=False)
        self.assertFalse(self.event(foreground=(123, 999)))
        self.event(down=False)
        self.assertTrue(self.event())

    def test_focus_loss_and_recovery(self):
        self.start()
        self.native.foreground_value = (999, 999)
        self.assertFalse(self.guard.status()['active'])
        self.assertFalse(self.guard._on_key(77, True, 0))
        self.native.foreground_value = (123, 456)
        self.assertTrue(self.guard.status()['active'])
        self.assertFalse(self.guard._on_key(77, False, 0))
        self.assertTrue(self.guard._on_key(77, True, 0))

    def test_no_condition_death_and_bad_observations(self):
        for observations in (None, {}, dict(self.state['observations'], classes=[]),
                             dict(self.state['observations'], classes=['death']),
                             dict(self.state['observations'], classes='bleeding'),
                             dict(self.state['observations'], generation=2),
                             dict(self.state['observations'], source='other')):
            self.update(state=dict(self.state, observations=observations))
            self.assertIsNone(self.guard._lease)
            self.assertEqual(self.native.installs, 0)

    def test_old_generation_rejected_after_paused_new_generation(self):
        self.start()
        self.update(state=dict(self.state, running=False, generation=2))
        self.update()
        self.assertIsNone(self.guard._lease)

    def test_source_reversion_and_observation_regression_rejected(self):
        self.start()
        other = copy.deepcopy(self.state)
        other['source'] = other['observations']['source'] = 'newgame'
        self.update(state=other)
        self.assertEqual(self.guard._lease.source, 'newgame')
        self.update()
        self.assertIsNone(self.guard._lease)
        other['observations']['timestamp'] = 99.9
        self.update(state=other)
        self.assertIsNone(self.guard._lease)

    def test_system_keys_and_combinations_always_pass(self):
        self.start()
        for vk in (27, 16, 17, 18, 91, 92, 160, 161, 162, 163, 164, 165):
            self.assertFalse(self.event(vk))
            self.assertFalse(self.event(vk, False))
        for modifier in (17, 18, 91, 92, 162, 163, 164, 165):
            self.event(modifier)
            self.assertFalse(self.event('Tab'))
            self.event('Tab', False)
            self.event(modifier, False)
        self.assertFalse(self.event(modifiers=True))
        self.event(down=False)
        self.assertFalse(self.event(flags=0x20))  # LLKHF_ALTDOWN
        self.event(down=False)
        self.assertFalse(self.event(flags=0x10))  # injected input

    def test_passed_down_never_loses_keyup_or_repeat(self):
        self.start()
        self.guard.clear('inactive')
        self.assertFalse(self.event())
        self.update()
        self.assertFalse(self.event())
        self.assertFalse(self.event(down=False))
        self.assertTrue(self.event())
        self.assertTrue(self.event(down=False))
        self.assertFalse(self.event(down=False))  # unmatched keyup

    def test_existing_held_key_is_seeded_as_passed(self):
        self.native.held = {77}
        self.start()
        self.assertFalse(self.event())
        self.assertFalse(self.event(down=False))
        self.assertTrue(self.event())

    def test_config_changes_and_clear_release_blocked_pair(self):
        self.start()
        self.assertTrue(self.event())
        self.cfg['overlay_key_guard']['keys'] = ['Tab']
        self.update()
        self.assertFalse(self.event(down=False))
        self.assertTrue(self.event('Tab'))
        self.guard.clear('transition')
        self.assertFalse(self.event('Tab', False))
        self.assertFalse(self.guard.status()['active'])
        self.assertEqual(self.guard.status()['reason'], 'transition')

    def test_backend_exception_fails_open_and_preserves_pair(self):
        self.start()
        original = self.native.foreground
        self.native.foreground = lambda: (_ for _ in ()).throw(OSError('unavailable'))
        self.assertFalse(self.guard._on_key(77, True, 0))
        self.native.foreground = original
        self.assertFalse(self.guard._on_key(77, False, 0))

    def test_close_is_idempotent_and_cannot_restart(self):
        self.start()
        self.guard.close()
        self.guard.close()
        self.assertEqual(self.native.uninstalls, 1)
        self.assertFalse(self.guard.status()['installed'])
        self.update()
        self.assertIsNone(self.guard._lease)
        self.assertEqual(self.native.installs, 1)

    def test_close_during_startup_prevents_install(self):
        self.native.preparing = threading.Event()
        self.native.release_prepare = threading.Event()
        self.update()
        self.assertTrue(self.native.preparing.wait(1))
        finished = threading.Event()

        def closer():
            self.guard.close()
            finished.set()

        closer_thread = threading.Thread(target=closer)
        closer_thread.start()
        # Synchronize with close's state publication before releasing prepare.
        with self.guard._control:
            self.assertTrue(self.guard._closed)
        self.native.release_prepare.set()
        self.assertTrue(finished.wait(1))
        closer_thread.join(1)
        self.assertEqual(self.native.installs, 0)
        self.assertIsNone(self.guard._thread)

    def test_hook_install_error_is_visible_and_fail_open(self):
        def broken_install(handler):
            self.native.ready.set()
            raise OSError('hook denied')
        self.native.install = broken_install
        self.update()
        self.assertTrue(self.native.ready.wait(1))
        self.guard.close()
        self.assertIn('hook denied', self.guard.status()['error'])
        self.assertFalse(self.guard.status()['active'])

    def wait_worker(self):
        thread = self.guard._thread
        if thread is not None:
            thread.join(1)
            self.assertFalse(thread.is_alive())

    def test_failed_install_is_latched_until_disabled_or_keys_change(self):
        attempts = []

        def broken_install(handler):
            attempts.append(1)
            raise OSError('Win32 denied')

        self.native.install = broken_install
        self.update()
        self.wait_worker()
        for _ in range(12):
            self.update()
        self.assertEqual(len(attempts), 1)
        self.assertIn('Win32 denied', self.guard.status()['error'])
        self.assertIn('请关闭再开启或更改按键', self.guard.status()['reason'])
        self.cfg['overlay_key_guard']['keys'] = ['Tab']
        self.update()
        self.wait_worker()
        self.assertEqual(len(attempts), 2)
        self.cfg['overlay_key_guard']['enabled'] = False
        self.update()
        self.cfg['overlay_key_guard']['enabled'] = True
        self.update()
        self.wait_worker()
        self.assertEqual(len(attempts), 3)

    def test_disabling_requests_async_uninstall_and_reenable_restarts(self):
        self.start()
        self.cfg['overlay_key_guard']['enabled'] = False
        self.update()
        self.assertIsNone(self.guard._lease)
        self.wait_worker()
        self.assertEqual(self.native.uninstalls, 1)
        self.assertFalse(self.guard.status()['installed'])
        self.native.ready.clear()
        self.cfg['overlay_key_guard']['enabled'] = True
        self.start()
        self.assertEqual(self.native.installs, 2)

    def test_disable_does_not_wait_for_slow_uninstall(self):
        self.start()
        uninstall_entered = threading.Event()
        finish_uninstall = threading.Event()
        original = self.native.uninstall

        def slow_uninstall(handle):
            uninstall_entered.set()
            if not finish_uninstall.wait(2):
                raise RuntimeError('test uninstall timed out')
            original(handle)

        self.native.uninstall = slow_uninstall
        self.cfg['overlay_key_guard']['enabled'] = False
        self.update()
        self.assertTrue(uninstall_entered.wait(1))
        self.assertFalse(self.event())
        finish_uninstall.set()
        self.wait_worker()

    def test_concurrent_clear_invalidates_inflight_update(self):
        self.start()
        entered = threading.Event()
        release = threading.Event()
        original = self.guard._candidate

        def delayed_candidate(*args):
            lease, reason = original(*args)
            entered.set()
            if not release.wait(1):
                raise RuntimeError('test candidate timed out')
            return lease, reason

        self.guard._candidate = delayed_candidate
        updater = threading.Thread(target=self.update)
        updater.start()
        self.assertTrue(entered.wait(1))
        self.guard.clear('正在停止，按键全部放行')
        release.set()
        updater.join(1)
        self.assertFalse(updater.is_alive())
        self.assertFalse(self.guard.status()['active'])
        self.assertFalse(self.event())
        self.assertIsNone(self.guard._lease)

    def test_close_timeout_reports_incomplete_exit(self):
        class StuckThread:
            def join(self, timeout):
                self.timeout = timeout

            def is_alive(self):
                return True

        self.guard._thread = StuckThread()
        try:
            with self.assertRaisesRegex(RuntimeError, '线程尚未退出'):
                self.guard.close()
            self.assertIsNone(self.guard._lease)
            self.assertFalse(self.guard.status()['active'])
            self.assertIn('尚未退出', self.guard.status()['reason'])
        finally:
            self.guard._thread = None


@unittest.skipUnless(os.name == 'nt' and os.environ.get('SQUAD_TEST_NATIVE_KEY_GUARD') == '1',
                     'explicitly opt in to a pass-through native lifecycle check')
class NativeLifecycleTest(unittest.TestCase):
    def test_windows_hook_message_loop_and_uninstall_always_pass_through(self):
        # This callback never records key values, never blocks, and emits no input.
        ready, stopped, stop = threading.Event(), threading.Event(), threading.Event()
        state, errors = {}, []

        def worker():
            backend, handle = None, None
            try:
                backend = _WindowsHook()
                state['backend'] = backend
                state['thread_id'] = backend.prepare()
                handle = backend.install(lambda *_: False)
                state['installed'] = bool(handle)
                ready.set()
                backend.pump(stop)
            except Exception as exc:
                errors.append(str(exc))
                ready.set()
            finally:
                if handle is not None:
                    try:
                        backend.uninstall(handle)
                        state['uninstalled'] = True
                    except Exception as exc:
                        errors.append(str(exc))
                stopped.set()

        thread = threading.Thread(target=worker, name='NativePassThroughCheck', daemon=True)
        thread.start()
        try:
            self.assertTrue(ready.wait(2))
            self.assertFalse(errors, errors)
            self.assertTrue(state.get('installed'))
        finally:
            stop.set()
            if state.get('backend') and state.get('thread_id'):
                state['backend'].wake(state['thread_id'])
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertTrue(stopped.is_set())
        self.assertFalse(errors, errors)
        self.assertTrue(state.get('uninstalled'))


if __name__ == '__main__':
    unittest.main()

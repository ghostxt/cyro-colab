# -*- coding: utf-8 -*-
"""cryo_colab.user_store 单元测试：密码哈希、账号生命周期、防爆破、抗 IP 漂移会话与 CU 账本。"""
from __future__ import annotations

import os
import stat
import unittest
from pathlib import Path
from unittest import mock

from cryo_colab import user_store
from tests._helpers import CryoTestCase


class UserStoreLifecycleTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.db_path = self.config_dir / "sub" / "auth.db"
        p = mock.patch.object(user_store, "AUTH_DB_PATH", self.db_path)
        p.start()
        self.addCleanup(p.stop)
        user_store.reset_rate_limits()

    def test_db_created_with_strict_permissions_and_empty_setup_state(self):
        self.assertFalse(user_store.ensure_initialized())
        self.assertTrue(self.db_path.is_file())
        mode = stat.S_IMODE(os.stat(self.db_path).st_mode)
        self.assertEqual(mode, 0o600)

    def test_env_seed_initializes_admin_once_without_overwriting(self):
        self.patch_env(CRYO_ADMIN_PASSWORD="InitialAdmin#2026")
        self.assertTrue(user_store.ensure_initialized())
        admin = user_store.authenticate("ADMIN", "InitialAdmin#2026")
        self.assertEqual((admin["username"], admin["role"]), ("admin", "admin"))
        self.assertNotIn("password_hash", admin)
        user_store.change_own_password("admin", "InitialAdmin#2026", "ChangedAdmin#2026")
        self.assertTrue(user_store.ensure_initialized())
        self.assertEqual(user_store.authenticate("admin", "ChangedAdmin#2026")["username"], "admin")

    def test_validation_rejects_weak_passwords_and_illegal_usernames(self):
        for bad_user in ("", "a", "../etc", "bad space", "-start", "a..b", "x" * 40):
            with self.assertRaises(ValueError, msg=bad_user):
                user_store.validate_username(bad_user)
        for bad_pwd in ("", "short7!", "x" * 129):
            with self.assertRaises(ValueError):
                user_store.validate_password(bad_pwd)

    def test_create_update_disable_and_last_admin_protection(self):
        user_store.create_user("admin", "AdminPass#123", role="admin")
        alice = user_store.create_user("Alice", "AlicePass#123", role="user", cu_limit=12.5)
        self.assertEqual((alice["username"], alice["role"], alice["cu_limit"]), ("alice", "user", 12.5))
        with self.assertRaises(ValueError):
            user_store.create_user("alice", "Duplicate#123")
        with self.assertRaises(ValueError):
            user_store.update_user("admin", disabled=True)
        with self.assertRaises(ValueError):
            user_store.update_user("admin", role="user")
        with self.assertRaises(ValueError):
            user_store.delete_user("admin")
        user_store.update_user("alice", role="admin")
        user_store.delete_user("admin", actor="alice")
        names = [u["username"] for u in user_store.list_users()]
        self.assertEqual(names, ["alice"])
        with self.assertRaises(ValueError):
            user_store.delete_user("alice", actor="alice")

    def test_session_survives_proxy_ip_change_and_revokes_on_password_or_disable(self):
        user_store.create_user("bob", "BobSecret#123", role="user")
        session_tok, csrf_tok = user_store.issue_session("bob", ttl_sec=3600)
        verified = user_store.verify_session(session_tok)
        self.assertIsNotNone(verified)
        self.assertEqual((verified["username"], verified["csrf_token"]), ("bob", csrf_tok))
        self.assertIsNone(user_store.verify_session(session_tok + "tamper"))

        user_store.change_own_password("bob", "BobSecret#123", "BobNewSecret#456")
        self.assertIsNone(user_store.verify_session(session_tok))

        tok2, _ = user_store.issue_session("bob", ttl_sec=3600)
        self.assertIsNotNone(user_store.verify_session(tok2))
        user_store.admin_reset_password("bob", "AdminReset#789")
        self.assertIsNone(user_store.verify_session(tok2))

        tok3, _ = user_store.issue_session("bob", ttl_sec=3600)
        user_store.create_user("root_adm", "RootPass#123", role="admin")
        user_store.update_user("bob", disabled=True)
        self.assertIsNone(user_store.verify_session(tok3))

    def test_per_username_rate_limit_does_not_block_other_users_on_shared_proxy(self):
        user_store.create_user("alice", "AlicePass#123", role="user")
        user_store.create_user("charlie", "CharliePass#123", role="user")
        for _ in range(user_store.MAX_LOGIN_FAILURES):
            with self.assertRaises(PermissionError):
                user_store.authenticate("alice", "WrongPass#000")
        with self.assertRaises(user_store.AuthRateLimitError) as locked:
            user_store.authenticate("alice", "AlicePass#123")
        self.assertGreater(locked.exception.retry_after, 0)
        # 同一个机场出口下的其他用户不受影响
        ok = user_store.authenticate("charlie", "CharliePass#123")
        self.assertEqual(ok["username"], "charlie")
        # 管理员重置密码后自动解除锁定
        user_store.admin_reset_password("alice", "AliceReset#999")
        self.assertEqual(user_store.authenticate("alice", "AliceReset#999")["username"], "alice")

    def test_dual_bucket_rate_limit_prevents_admin_dos_and_password_spraying(self):
        user_store.create_user("admin", "AdminPass#123", role="admin")
        for _ in range(user_store.MAX_LOGIN_FAILURES):
            with self.assertRaises(PermissionError):
                user_store.authenticate("admin", "WrongPass#000", client_ip="1.1.1.1")
        with self.assertRaises(user_store.AuthRateLimitError):
            user_store.authenticate("admin", "AdminPass#123", client_ip="1.1.1.1")
        # 其他 IP 的合法管理员不被攻击者锁死
        self.assertEqual(user_store.authenticate("admin", "AdminPass#123", client_ip="2.2.2.2")["username"], "admin")
        # 单 IP 轮换不同用户名喷洒密码达到上限后被整 IP 限流
        for i in range(user_store.MAX_IP_FAILURES):
            with self.assertRaises(PermissionError):
                user_store.authenticate("spray" + str(i), "WrongPass#000", client_ip="3.3.3.3")
        with self.assertRaises(user_store.AuthRateLimitError):
            user_store.authenticate("admin", "AdminPass#123", client_ip="3.3.3.3")

    def test_rate_limit_prunes_expired_entries_without_clearing_active_failures(self):
        user_store.create_user("admin", "AdminPass#123", role="admin")
        for _ in range(user_store.MAX_LOGIN_FAILURES - 1):
            with self.assertRaises(PermissionError):
                user_store.authenticate("admin", "WrongPass#000", client_ip="4.4.4.4")
        # 攻击者刷入 2100 条旧/无关记录试图冲掉 4.4.4.4 的失败计数
        with user_store._RATE_LOCK:
            for i in range(2100):
                user_store._FAILURES["p:9.9.9.9:old" + str(i)] = [1.0]
        # 仅过期记录被清理，4.4.4.4 的近期 4 次失败计数保留，第 5 次失败立即触发锁定
        with self.assertRaises(PermissionError):
            user_store.authenticate("admin", "WrongPass#000", client_ip="4.4.4.4")
        with self.assertRaises(user_store.AuthRateLimitError):
            user_store.authenticate("admin", "AdminPass#123", client_ip="4.4.4.4")

    def test_revoke_session_invalidates_only_target_cookie_on_server(self):
        user_store.create_user("alice", "AlicePass#123", role="user")
        tok_a, _ = user_store.issue_session("alice")
        tok_b, _ = user_store.issue_session("alice")
        user_store.revoke_session(tok_a)
        self.assertIsNone(user_store.verify_session(tok_a))
        self.assertEqual(user_store.verify_session(tok_b)["username"], "alice")

    def test_upsert_cli_password_creates_first_admin_and_resets_existing(self):
        created = user_store.upsert_cli_password("admin", "CliBootstrap#123")
        self.assertEqual((created["username"], created["role"]), ("admin", "admin"))
        member = user_store.upsert_cli_password("dave", "DavePass#123")
        self.assertEqual((member["username"], member["role"]), ("dave", "user"))
        tok, _ = user_store.issue_session("dave")
        user_store.upsert_cli_password("dave", "DaveReset#456")
        self.assertIsNone(user_store.verify_session(tok))
        self.assertEqual(user_store.authenticate("dave", "DaveReset#456")["username"], "dave")


class CuLedgerTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.db_path = self.config_dir / "ledger.db"
        p = mock.patch.object(user_store, "AUTH_DB_PATH", self.db_path)
        p.start()
        self.addCleanup(p.stop)

    def test_proportional_rate_splitting_across_single_and_multiple_gpus(self):
        # 单实例直接采用实测总速率
        self.assertAlmostEqual(user_store.compute_app_rate("L4", 1.80, ["L4"]), 1.80)
        # 无实测速率时回退档位基准值
        self.assertAlmostEqual(user_store.compute_app_rate("L4", None, ["L4"]), 1.54)
        # 多实例并发时按 GPU 权重比例拆分总速率，分摊之和等于实测总速率
        r_g4 = user_store.compute_app_rate("G4", 11.59, ["G4", "L4"])
        r_l4 = user_store.compute_app_rate("L4", 11.59, ["G4", "L4"])
        self.assertAlmostEqual(r_g4 + r_l4, 11.59, places=5)
        self.assertGreater(r_g4, r_l4 * 5)

    def test_session_cu_accumulation_quota_enforcement_and_reset(self):
        user_store.create_user("alice", "AlicePass#123", role="user", cu_limit=2.0)
        user_store.check_can_start("alice")
        sid = user_store.begin_cu_session("qwen2.5-7b-l4", "alice", "L4")
        self.assertGreater(sid, 0)

        snap1 = user_store.record_cu_delta(sid, 1.25)
        self.assertAlmostEqual(snap1["cu_used"], 1.25, places=4)
        self.assertFalse(snap1["over_quota"])

        snap2 = user_store.record_cu_delta(sid, 0.85)
        self.assertAlmostEqual(snap2["cu_used"], 2.10, places=4)
        self.assertTrue(snap2["over_quota"])
        user_store.end_cu_session(sid, "quota_exceeded")

        with self.assertRaises(PermissionError) as denied:
            user_store.check_can_start("alice")
        self.assertIn("配额", str(denied.exception))

        logs = user_store.list_cu_sessions(username="alice")
        self.assertEqual(len(logs), 1)
        self.assertEqual((logs[0]["app_name"], logs[0]["end_reason"]), ("qwen2.5-7b-l4", "quota_exceeded"))
        self.assertAlmostEqual(logs[0]["cu_burned"], 2.10, places=4)

        updated = user_store.update_user("alice", cu_limit=5.0, reset_cu_used=True)
        self.assertEqual((updated["cu_used"], updated["cu_limit"]), (0.0, 5.0))
        user_store.check_can_start("alice")


if __name__ == "__main__":
    unittest.main()

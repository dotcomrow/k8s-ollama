import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


class PreviewOpenWebUI(TestCase):
    def setUp(self):
        document = next(
            yaml.safe_load_all((ROOT / "manifests/15-openwebui-auth-bridge.yaml").read_text())
        )
        self.bridge = {}
        with patch.dict(
            os.environ,
            {
                "ALLOWED_MEMBERSHIP_ROLES": "research_application_users",
                "PREVIEW_REQUIRED_MEMBERSHIP_ROLES":
                    "suncoast-research-preview-testers,suncoast-research-storage-1gb",
            },
        ):
            exec(compile(document["data"]["app.py"], "openwebui-bridge-app.py", "exec"), self.bridge)

        self.user = str(uuid4())
        self.workspace = str(uuid4())
        self.chat = str(uuid4())
        self.body = {"user_id": self.user, "workspace_id": self.workspace}
        self.route = "/internal/preview-workspace-chats/purge"
        self.client = TestClient(self.bridge["cleanup_app"])

    def test_preview_requires_both_roles_and_production_role_still_works(self):
        authorized = self.bridge["has_approved_membership"]
        preview_role, storage_role = sorted(self.bridge["PREVIEW_REQUIRED_MEMBERSHIP_ROLES"])
        self.assertFalse(authorized(set()))
        self.assertFalse(authorized({preview_role}))
        self.assertFalse(authorized({storage_role}))
        self.assertTrue(authorized({preview_role, storage_role}))
        self.assertTrue(authorized({"research_application_users"}))

    def test_cleanup_route_is_absent_from_token_exchange_listener(self):
        self.assertEqual(TestClient(self.bridge["app"]).post(self.route, json=self.body).status_code, 404)
        self.assertEqual(self.client.post(self.route, json={"user_id": self.user, "workspace_id": "../bad"}).status_code, 422)

    def test_empty_workspace_does_not_need_a_model_grant_or_a_token(self):
        self.bridge["pending_preview_chats"] = Mock(return_value=[])
        self.bridge["mint_webui_token"] = Mock(side_effect=AssertionError("Token should not be minted"))
        response = self.client.post(self.route, json=self.body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"result": "purged"})
        self.bridge["pending_preview_chats"].assert_called_once_with(self.user, self.workspace)

    def test_cleanup_uses_scoped_chat_ids_and_never_returns_a_token(self):
        self.bridge["pending_preview_chats"] = Mock(side_effect=[[self.chat], []])
        self.bridge["require_current_model_access"] = Mock(side_effect=AssertionError("No active model access"))
        self.bridge["mint_webui_token"] = Mock(return_value=("private-fixture-token", 45))
        self.bridge["delete_preview_chat"] = Mock(return_value=True)
        response = self.client.post(self.route, json=self.body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"result": "purged"})
        self.bridge["mint_webui_token"].assert_called_once_with(self.user, ttl=45)
        self.assertEqual(self.bridge["delete_preview_chat"].call_args.args[:2], ("private-fixture-token", self.chat))
        self.assertEqual(self.bridge["pending_preview_chats"].call_count, 2)

    def test_cleanup_retries_if_a_chat_remains(self):
        self.bridge["pending_preview_chats"] = Mock(return_value=[self.chat])
        self.bridge["mint_webui_token"] = Mock(return_value=("private-fixture-token", 45))
        self.bridge["delete_preview_chat"] = Mock(return_value=True)
        self.assertEqual(self.client.post(self.route, json=self.body).status_code, 503)

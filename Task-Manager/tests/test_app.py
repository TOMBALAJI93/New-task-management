import os
import tempfile
import unittest


temp_database = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
temp_database.close()
os.environ["TASK_MANAGER_DB"] = temp_database.name
os.environ["SECRET_KEY"] = "test-secret-key"

from app import app
from database import get_connection


class TaskManagerTestCase(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.client = app.test_client()
        with get_connection() as connection:
            connection.execute("DELETE FROM tasks")
            connection.execute("DELETE FROM users")

    def register(self, name="Test User", email="test@example.com", password="password123"):
        return self.client.post(
            "/register",
            data={
                "full_name": name,
                "email": email,
                "password": password,
                "confirm_password": password,
            },
        )

    def login(self, email="test@example.com", password="password123"):
        return self.client.post(
            "/login", data={"email": email, "password": password}
        )

    def test_registration_login_logout_flow(self):
        response = self.register()
        self.assertEqual(response.status_code, 302)

        response = self.login()
        self.assertEqual(response.status_code, 302)
        response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Welcome, Test User", response.data)

        response = self.client.get("/logout")
        self.assertEqual(response.status_code, 302)
        response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 302)

    def test_task_crud_toggle_and_search(self):
        self.register()
        self.login()

        response = self.client.post(
            "/tasks/add",
            data={
                "title": "Write report",
                "description": "Quarterly report",
                "due_date": "2030-01-15",
                "priority": "High",
                "status": "Pending",
            },
        )
        self.assertEqual(response.status_code, 302)

        with get_connection() as connection:
            task = connection.execute("SELECT * FROM tasks").fetchone()

        self.assertIsNotNone(task)
        self.assertEqual(task["title"], "Write report")

        response = self.client.post(
            f"/tasks/{task['id']}/toggle",
        )
        self.assertEqual(response.status_code, 302)

        response = self.client.post(
            f"/tasks/{task['id']}/edit",
            data={
                "title": "Write final report",
                "description": "Updated",
                "due_date": "2030-01-16",
                "priority": "Medium",
                "status": "Completed",
            },
        )
        self.assertEqual(response.status_code, 302)

        response = self.client.get("/dashboard?search=final")
        self.assertIn(b"Write final report", response.data)

        response = self.client.post(f"/tasks/{task['id']}/delete")
        self.assertEqual(response.status_code, 302)

    def test_users_cannot_access_another_users_tasks(self):
        self.register(name="First User", email="first@example.com")
        self.login(email="first@example.com")
        self.client.post(
            "/tasks/add",
            data={
                "title": "Private task",
                "description": "",
                "due_date": "2030-01-15",
                "priority": "Low",
                "status": "Pending",
            },
        )
        with get_connection() as connection:
            task = connection.execute("SELECT id FROM tasks").fetchone()

        self.client.get("/logout")
        self.register(name="Second User", email="second@example.com")
        self.login(email="second@example.com")

        response = self.client.get(f"/tasks/{task['id']}/edit")
        self.assertEqual(response.status_code, 404)
        response = self.client.post(f"/tasks/{task['id']}/delete")
        self.assertEqual(response.status_code, 404)

    def test_duplicate_email_and_password_mismatch_are_rejected(self):
        self.register()
        response = self.register()
        self.assertIn(b"An account with this email already exists", response.data)

        response = self.client.post(
            "/register",
            data={
                "full_name": "Mismatch User",
                "email": "mismatch@example.com",
                "password": "password123",
                "confirm_password": "different123",
            },
        )
        self.assertIn(b"do not match", response.data)


if __name__ == "__main__":
    unittest.main()

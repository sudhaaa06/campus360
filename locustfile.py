"""Locust controlled performance & load test suite for Campus360."""
from locust import HttpUser, between, task


class Campus360UserBehavior(HttpUser):
    wait_time = between(0.2, 0.8)

    @task(4)
    def health_check(self):
        self.client.get("/health/")

    @task(3)
    def pwa_shell_and_manifest(self):
        self.client.get("/manifest.webmanifest")
        self.client.get("/offline/")

    @task(2)
    def authenticated_student_dashboard(self):
        self.client.get("/auth/dashboard/student/", name="/auth/dashboard/student/")

    @task(2)
    def authenticated_notifications_and_attendance(self):
        self.client.get("/notifications/", name="/notifications/")
        self.client.get("/attendance/my/", name="/attendance/my/")

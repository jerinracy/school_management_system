"""Role-based permissions for exam configurations, schedules, and mark entries.

Batch C (2026-12-05) — DRAFT, sandbox only.

The teacher / staff_profile / role-name-contains-"Teacher" fallbacks
are DELETED. Teachers pass these gates because the seeded teacher role
holds the real codenames (``exams.view``, ``exams.enter_marks``) — not
because of who they are. A bare staff_profile (or a role merely named
"Teacher") grants nothing.
"""

from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.accounts.permissions import HasModulePermission

CanManageExams = HasModulePermission("exams.manage")
CanLockMarks = HasModulePermission("exams.lock_marks")
CanViewExams = HasModulePermission("exams.view")
CanEnterMarks = HasModulePermission("exams.enter_marks")
